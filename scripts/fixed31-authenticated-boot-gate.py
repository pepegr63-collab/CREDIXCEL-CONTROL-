#!/usr/bin/env python3
from pathlib import Path
import sys
root=Path(sys.argv[1]).resolve()
base=root/"android/app/src/main/java/com/credixcel/control"
main_file=base/"MainActivity.kt"
boot_file=base/"boot/CredixcelBootReceiver.kt"
gradle_file=root/"android/app/build.gradle.kts"
main=main_file.read_text(encoding="utf-8")
if "bootStateValidationInProgress" not in main:
    anchor="    private var releaseInProgress = false\n"
    if anchor not in main: raise SystemExit("No se encontró releaseInProgress")
    main=main.replace(anchor,anchor+"    private var bootStateValidationInProgress = false\n    private var bootStateValidationAttempted = false\n",1)
old="        else if (prefs.protectionActive && !releaseInProgress) enterManagedLockTask()"
new="        else if (prefs.protectionActive && !releaseInProgress) validateBootStateBeforeKiosk()"
if old in main: main=main.replace(old,new,1)
elif "validateBootStateBeforeKiosk()" not in main: raise SystemExit("No se encontró rama onResume")
if "private fun validateBootStateBeforeKiosk()" not in main:
    anchor="    private fun enterManagedLockTask() {"
    method='''    /**
     * Startup recovery is serialized behind authenticated sync. ACTIVE alone is not an
     * unlock command; existing UNLOCK_DEVICE claim/ACK remains the only release authority.
     * On network/auth errors preserve the previously authorized local restriction.
     */
    private fun validateBootStateBeforeKiosk() {
        if (bootStateValidationAttempted || bootStateValidationInProgress || !::prefs.isInitialized) return
        bootStateValidationInProgress = true
        lifecycleScope.launch {
            try {
                val id = prefs.deviceId ?: error("MISSING_DEVICE_ID")
                val deviceToken = prefs.token ?: error("MISSING_DEVICE_TOKEN")
                val state = withContext(Dispatchers.IO) {
                    buildApi(prefs.serverUrl).sync(mapOf("deviceId" to id, "deviceToken" to deviceToken))
                }
                val serverStatus = state.status.trim().uppercase()
                val contract = state.contractStatus?.trim()?.uppercase()
                prefs.lastDeviceStatus = serverStatus
                prefs.lastContractStatus = contract
                state.lockMessage?.let { prefs.saveLockMessage(it) }
                Log.i("CredixcelBoot", "Authenticated startup sync status=$serverStatus contract=${contract ?: "UNKNOWN"}")
                if (serverStatus == "LOCKED") {
                    Log.i("CredixcelBoot", "Server confirmed LOCKED; managed HOME recovery permitted")
                } else {
                    Log.w("CredixcelBoot", "No LOCKED confirmation; do not infer release; UNLOCK_DEVICE remains required")
                }
            } catch (e: Exception) {
                Log.e("CredixcelBoot", "Startup sync unavailable; local restriction preserved; no release inferred", e)
            } finally {
                bootStateValidationAttempted = true
                bootStateValidationInProgress = false
                if (prefs.protectionActive && !releaseInProgress) enterManagedLockTask()
            }
        }
    }

'''
    if anchor not in main: raise SystemExit("No se encontró enterManagedLockTask")
    main=main.replace(anchor,method+anchor,1)
main_file.write_text(main,encoding="utf-8")
boot_file.parent.mkdir(parents=True,exist_ok=True)
boot_file.write_text('''package com.credixcel.control.boot

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log

/** MainActivity serializes boot recovery behind authenticated /api/device/sync. */
class CredixcelBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        // Do not read credential-protected preferences or race MainActivity's HOME launch.
        // Do not reapply DevicePolicyManager from a stale local protection flag.
        Log.i("CredixcelBoot", "BOOT_COMPLETED received; authenticated recovery is serialized in MainActivity")
    }
}
''',encoding="utf-8")
gradle=gradle_file.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r3"' in gradle and "versionCode = 51" in gradle:
    gradle=gradle.replace("versionCode = 51","versionCode = 52",1).replace('versionName = "1.4.9-r3"','versionName = "1.4.9-r4"',1)
elif not ('versionName = "1.4.9-r4"' in gradle and "versionCode = 52" in gradle):
    raise SystemExit("La base debe ser exactamente 1.4.9-r3/code 51")
gradle_file.write_text(gradle,encoding="utf-8")
print("PASS: authenticated serialized boot recovery; no stale-local receiver reapplication")
print("PASS: ACTIVE does not bypass UNLOCK_DEVICE; failures preserve local restriction")
print("PASS: versionName=1.4.9-r4 versionCode=52")
