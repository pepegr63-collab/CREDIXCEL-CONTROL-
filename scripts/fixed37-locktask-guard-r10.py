#!/usr/bin/env python3
from pathlib import Path
import sys
root=Path(sys.argv[1]).resolve()
device_path=root/"android/app/src/main/java/com/credixcel/control/device/DeviceActions.kt"
main_path=root/"android/app/src/main/java/com/credixcel/control/MainActivity.kt"
boot_path=root/"android/app/src/main/java/com/credixcel/control/boot/CredixcelBootReceiver.kt"
gradle_path=root/"android/app/build.gradle.kts"
for p in (device_path,main_path,boot_path,gradle_path):
    if not p.is_file(): raise SystemExit(f"Missing expected r9 source file: {p}")
device=device_path.read_text(encoding="utf-8")
if "import com.credixcel.control.BootTrace" not in device:
    device=device.replace("import com.credixcel.control.MainActivity\n","import com.credixcel.control.MainActivity\nimport com.credixcel.control.BootTrace\n",1)
old='''            val manager = dpm(context)
            manager.setLockTaskPackages(admin(context), arrayOf(context.packageName))'''
new='''            val manager = dpm(context)
            val beforePermitted = manager.isLockTaskPermitted(context.packageName)
            BootTrace.record(context, "KIOSK_CONFIGURE_BEGIN owner=true permittedBefore=$beforePermitted")
            manager.setLockTaskPackages(admin(context), arrayOf(context.packageName))
            var permittedAfter = manager.isLockTaskPermitted(context.packageName)
            if (!permittedAfter) {
                BootTrace.record(context, "KIOSK_CONFIGURE_RETRY package=\${context.packageName}")
                manager.setLockTaskPackages(admin(context), arrayOf(context.packageName))
                permittedAfter = manager.isLockTaskPermitted(context.packageName)
            }
            BootTrace.record(context, "KIOSK_CONFIGURE_ALLOWLIST permittedAfter=$permittedAfter")'''
if old not in device: raise SystemExit("configureKiosk DPM write block not found")
device=device.replace(old,new,1)
device=device.replace('''            val permitted = manager.isLockTaskPermitted(context.packageName)
            val homeSelected = isManagedHomePreferred(context)''','''            val permitted = manager.isLockTaskPermitted(context.packageName)
            val homeSelected = isManagedHomePreferred(context)
            BootTrace.record(context, "KIOSK_CONFIGURE_RESULT permitted=$permitted homePreferred=$homeSelected")''',1)
device=device.replace('''    fun clearKioskConfiguration(context: Context): Boolean {
        if (!isDeviceOwner(context)) return false
        return try {
            val manager = dpm(context)''','''    fun clearKioskConfiguration(context: Context, reason: String): Boolean {
        if (!isDeviceOwner(context)) {
            BootTrace.record(context, "KIOSK_CLEAR_REJECTED_NOT_DEVICE_OWNER reason=$reason")
            return false
        }
        return try {
            val manager = dpm(context)
            val before = manager.isLockTaskPermitted(context.packageName)
            val caller = Throwable().stackTrace.take(8).joinToString(" <- ") { it.className + "." + it.methodName }
            BootTrace.record(context, "KIOSK_CLEAR_BEGIN reason=$reason permittedBefore=$before caller=$caller")''',1)
device=device.replace('''            manager.setLockTaskPackages(admin(context), emptyArray<String>())
            !manager.isLockTaskPermitted(context.packageName)''','''            manager.setLockTaskPackages(admin(context), emptyArray<String>())
            val cleared = !manager.isLockTaskPermitted(context.packageName)
            BootTrace.record(context, "KIOSK_CLEAR_RESULT reason=$reason cleared=$cleared")
            cleared''',1)
device=device.replace('''        } catch (_: SecurityException) {
            false
        } catch (_: IllegalStateException) {
            false
        } catch (_: IllegalArgumentException) {
            false
        }
    }

    fun applyUninstallPolicy''','''        } catch (error: Exception) {
            BootTrace.record(context, "KIOSK_CLEAR_EXCEPTION reason=$reason type=\${error.javaClass.simpleName}")
            android.util.Log.e("CredixcelKiosk", "clearKioskConfiguration failed reason=$reason", error)
            false
        }
    }

    fun applyUninstallPolicy''',1)
device_path.write_text(device,encoding="utf-8")
main=main_path.read_text(encoding="utf-8")
old='''        releaseInProgress = true
        try {
            // Important: this app is both the kiosk package and persistent HOME.'''
new='''        val pendingId = prefs.pendingCommandId
        val pendingAction = prefs.pendingCommandAction
        if (pendingId.isNullOrBlank() || pendingAction != "UNLOCK_DEVICE") {
            BootTrace.record(this, "UNLOCK_REJECTED_NO_AUTHENTICATED_PENDING_COMMAND")
            return "UNLOCK_REJECTED_NO_AUTHENTICATED_PENDING_COMMAND"
        }
        releaseInProgress = true
        BootTrace.record(this, "UNLOCK_FLOW_BEGIN commandIdPresent=true action=$pendingAction")
        try {
            // Important: this app is both the kiosk package and persistent HOME.'''
if old not in main: raise SystemExit("releaseKiosk guard insertion point not found")
main=main.replace(old,new,1)
main=main.replace("DeviceActions.clearKioskConfiguration(this)","DeviceActions.clearKioskConfiguration(this, \"authenticated_UNLOCK_DEVICE\")",1)
old='''        if (prefs.protectionActive && !releaseInProgress) {
            enterManagedLockTask()'''
new='''        val ownerNow = DeviceActions.isDeviceOwner(this)
        val lockTaskPermittedNow = ownerNow && DeviceActions.isLockTaskPermitted(this)
        BootTrace.record(this, "MAIN_RESUME_POLICY protectionActive=\${prefs.protectionActive} " +
            "deviceOwner=$ownerNow lockTaskPermitted=$lockTaskPermittedNow releaseInProgress=$releaseInProgress")
        if (prefs.protectionActive && !releaseInProgress) {
            enterManagedLockTask()'''
if old not in main: raise SystemExit("onResume local-first block not found")
main=main.replace(old,new,1)
old='''                if (!DeviceActions.isDeviceOwner(this@MainActivity) ||
                    !DeviceActions.configureKiosk(this@MainActivity) ||
                    !DeviceActions.isLockTaskPermitted(this@MainActivity) ||
                    !DeviceActions.applyFinancingProtection(this@MainActivity)) {
                    lockScreenVisible = true
                    return@launch
                }'''
new='''                val owner = DeviceActions.isDeviceOwner(this@MainActivity)
                val configured = owner && DeviceActions.configureKiosk(this@MainActivity)
                val permitted = owner && DeviceActions.isLockTaskPermitted(this@MainActivity)
                val financing = owner && configured && permitted &&
                    DeviceActions.applyFinancingProtection(this@MainActivity)
                BootTrace.record(this@MainActivity, "LOCK_ENTRY_POLICY owner=$owner configured=$configured " +
                    "permitted=$permitted financing=$financing")
                if (!owner || !configured || !permitted || !financing) {
                    lockScreenVisible = true
                    return@launch
                }'''
if old not in main: raise SystemExit("enterManagedLockTask policy block not found")
main=main.replace(old,new,1)
main_path.write_text(main,encoding="utf-8")
boot=boot_path.read_text(encoding="utf-8")
boot=boot.replace('''BootTrace.record(context, "MANAGED_HOME_ALIAS_ENABLED=$aliasEnabled")''','''val owner = com.credixcel.control.device.DeviceActions.isDeviceOwner(context)
        val permitted = owner && com.credixcel.control.device.DeviceActions.isLockTaskPermitted(context)
        BootTrace.record(context, "MANAGED_HOME_ALIAS_ENABLED=$aliasEnabled owner=$owner lockTaskPermitted=$permitted")''',1)
boot_path.write_text(boot,encoding="utf-8")
gradle=gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r9"' not in gradle or "versionCode = 57" not in gradle:
    raise SystemExit("Expected exact r9 base version 1.4.9-r9 / code 57")
gradle=gradle.replace('versionName = "1.4.9-r9"','versionName = "1.4.9-r10"',1).replace("versionCode = 57","versionCode = 58",1)
gradle_path.write_text(gradle,encoding="utf-8")
print("PASS: r10 authenticated unlock guard + Lock Task allowlist retry/trace + versionCode 58")
