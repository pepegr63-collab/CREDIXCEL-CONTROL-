#!/usr/bin/env python3
"""CREDIXCEL 1.4.0: verify persistent HOME policy and move boot DPM work off main thread."""
from pathlib import Path
import sys

root=Path(sys.argv[1])
base=root/"android/app/src/main"
device=base/"java/com/credixcel/control/device/DeviceActions.kt"
boot=base/"java/com/credixcel/control/boot/CredixcelBootReceiver.kt"
gradle=root/"android/app/build.gradle.kts"

s=device.read_text(encoding="utf-8")
start=s.index("    fun configureKiosk(context: Context): Boolean {")
end=s.index("\n    /** Remove only the kiosk HOME preference",start)
replacement=r'''    fun isManagedHomePreferred(context: Context): Boolean {
        val homeIntent = Intent(Intent.ACTION_MAIN).apply {
            addCategory(Intent.CATEGORY_HOME)
            addCategory(Intent.CATEGORY_DEFAULT)
        }
        val resolved = context.packageManager.resolveActivity(
            homeIntent,
            android.content.pm.PackageManager.MATCH_DEFAULT_ONLY
        )
        val actual = resolved?.activityInfo?.let { info ->
            ComponentName(info.packageName, info.name)
        }
        val expected = ComponentName(context, context.packageName + ".ManagedHomeAlias")
        android.util.Log.i(
            "CredixcelKiosk",
            "HOME resolved=$actual expected=$expected"
        )
        return actual == expected
    }

    /** Configure kiosk and verify Android reports our alias as the persistent HOME. */
    fun configureKiosk(context: Context): Boolean {
        if (!isDeviceOwner(context)) {
            android.util.Log.e("CredixcelKiosk", "configureKiosk rejected: app is not Device Owner")
            return false
        }
        return try {
            val manager = dpm(context)
            manager.setLockTaskPackages(admin(context), arrayOf(context.packageName))
            val managedHome = ComponentName(context, context.packageName + ".ManagedHomeAlias")
            context.packageManager.setComponentEnabledSetting(
                managedHome,
                android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                android.content.pm.PackageManager.DONT_KILL_APP
            )
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                manager.setLockTaskFeatures(admin(context), 0)
            }
            val homeFilter = IntentFilter(Intent.ACTION_MAIN).apply {
                addCategory(Intent.CATEGORY_HOME)
                addCategory(Intent.CATEGORY_DEFAULT)
            }
            manager.addPersistentPreferredActivity(admin(context), homeFilter, managedHome)
            val permitted = manager.isLockTaskPermitted(context.packageName)
            val homeSelected = isManagedHomePreferred(context)
            val success = permitted && homeSelected
            android.util.Log.i(
                "CredixcelKiosk",
                "configureKiosk permitted=$permitted managedHomePreferred=$homeSelected success=$success"
            )
            success
        } catch (e: SecurityException) {
            android.util.Log.e("CredixcelKiosk", "configureKiosk SecurityException", e)
            false
        } catch (e: IllegalStateException) {
            android.util.Log.e("CredixcelKiosk", "configureKiosk IllegalStateException", e)
            false
        } catch (e: IllegalArgumentException) {
            android.util.Log.e("CredixcelKiosk", "configureKiosk IllegalArgumentException", e)
            false
        }
    }
'''
s=s[:start]+replacement+s[end:]
device.write_text(s,encoding="utf-8")

boot.write_text(r'''package com.credixcel.control.boot

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.credixcel.control.data.Prefs
import com.credixcel.control.device.DeviceActions
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

class CredixcelBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        val pending = goAsync()
        val app = context.applicationContext
        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            try {
                val prefs = Prefs(app)
                if (!prefs.protectionActive) {
                    Log.i(TAG, "Boot: no locally persisted protection; normal HOME remains active")
                    return@launch
                }
                val owner = DeviceActions.isDeviceOwner(app)
                val configured = owner && DeviceActions.configureKiosk(app)
                val permitted = DeviceActions.isLockTaskPermitted(app)
                val homePreferred = DeviceActions.isManagedHomePreferred(app)
                val financing = configured && DeviceActions.applyFinancingProtection(app)
                Log.i(
                    TAG,
                    "Boot recovery owner=$owner configured=$configured permitted=$permitted " +
                        "managedHomePreferred=$homePreferred financing=$financing"
                )
                if (!owner || !configured || !permitted || !homePreferred || !financing) {
                    Log.e(TAG, "Boot recovery incomplete; local protection flag retained for diagnosis")
                }
            } catch (e: Exception) {
                Log.e(TAG, "Boot recovery exception; local protection flag retained", e)
            } finally {
                pending.finish()
            }
        }
    }

    companion object { private const val TAG = "CredixcelBoot" }
}
''',encoding="utf-8")

g=gradle.read_text(encoding="utf-8")
if 'versionName = "1.3.9"' not in g or "versionCode = 40" not in g:
    raise SystemExit("Expected input version 1.3.9/code 40")
g=g.replace('versionName = "1.3.9"','versionName = "1.4.0"',1).replace("versionCode = 40","versionCode = 41",1)
gradle.write_text(g,encoding="utf-8")
print("PASS: verified HOME preference, diagnostic logging, asynchronous BOOT_COMPLETED policy setup, version 1.4.0/code 41")
