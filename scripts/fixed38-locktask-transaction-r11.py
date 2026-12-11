#!/usr/bin/env python3
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
device_path = root / "android/app/src/main/java/com/credixcel/control/device/DeviceActions.kt"
main_path = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
gradle_path = root / "android/app/build.gradle.kts"

for path in (device_path, main_path, gradle_path):
    if not path.is_file():
        raise SystemExit(f"Missing expected r10 source file: {path}")

device = device_path.read_text(encoding="utf-8")

# A failed Lock Task setup must never disable the HOME recovery alias.
old_order = '''            val manager = dpm(context)
            val beforePermitted = manager.isLockTaskPermitted(context.packageName)'''
new_order = '''            val manager = dpm(context)
            val managedHome = ComponentName(context, context.packageName + ".ManagedHomeAlias")
            // Keep the recovery HOME alias enabled before attempting DPM allowlist writes.
            // If any later step fails, Android still has the managed HOME entry available.
            context.packageManager.setComponentEnabledSetting(
                managedHome,
                android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                android.content.pm.PackageManager.DONT_KILL_APP
            )
            BootTrace.record(context, "MANAGED_HOME_ALIAS_ENABLE_REQUESTED")
            val beforePermitted = manager.isLockTaskPermitted(context.packageName)'''
if old_order not in device:
    raise SystemExit("configureKiosk manager/allowlist insertion point not found")
device = device.replace(old_order, new_order, 1)

old_alias_block = '''            val managedHome = ComponentName(context, context.packageName + ".ManagedHomeAlias")
            context.packageManager.setComponentEnabledSetting(
                managedHome,
                android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                android.content.pm.PackageManager.DONT_KILL_APP
            )
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {'''
new_alias_block = '''            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {'''
if old_alias_block not in device:
    raise SystemExit("configureKiosk duplicate alias enable block not found")
device = device.replace(old_alias_block, new_alias_block, 1)

# Make cleanup transactional: it is permitted only for the authenticated UNLOCK path.
start = device.index("    fun clearKioskConfiguration(context: Context, reason: String): Boolean {")
end = device.index("\n    fun applyUninstallPolicy", start)
replacement = '''    fun clearKioskConfiguration(context: Context, reason: String): Boolean {
        if (!isDeviceOwner(context)) {
            BootTrace.record(context, "KIOSK_CLEAR_REJECTED_NOT_DEVICE_OWNER reason=$reason")
            return false
        }
        if (reason != "authenticated_UNLOCK_DEVICE") {
            BootTrace.record(context, "KIOSK_CLEAR_REJECTED_INVALID_REASON reason=$reason")
            return false
        }

        val manager = dpm(context)
        val managedHome = ComponentName(context, context.packageName + ".ManagedHomeAlias")
        val beforePermitted = manager.isLockTaskPermitted(context.packageName)
        val beforeAliasState = context.packageManager.getComponentEnabledSetting(managedHome)
        val caller = Throwable().stackTrace.take(8).joinToString(" <- ") {
            it.className + "." + it.methodName
        }
        BootTrace.record(
            context,
            "KIOSK_CLEAR_BEGIN reason=$reason permittedBefore=$beforePermitted " +
                "aliasStateBefore=$beforeAliasState caller=$caller"
        )

        return try {
            // Remove only CREDIXCEL's persistent HOME preference, then clear the allowlist.
            manager.clearPackagePersistentPreferredActivities(admin(context), context.packageName)
            manager.setLockTaskPackages(admin(context), emptyArray<String>())
            val permittedAfterClear = manager.isLockTaskPermitted(context.packageName)
            if (permittedAfterClear) {
                throw IllegalStateException("Lock Task allowlist remained authorized after clear")
            }

            // Disable the managed HOME alias last, only after the allowlist clear is verified.
            context.packageManager.setComponentEnabledSetting(
                managedHome,
                android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                android.content.pm.PackageManager.DONT_KILL_APP
            )
            val aliasStateAfter = context.packageManager.getComponentEnabledSetting(managedHome)
            if (aliasStateAfter != android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED) {
                throw IllegalStateException("Managed HOME alias disable was not confirmed")
            }

            BootTrace.record(
                context,
                "KIOSK_CLEAR_RESULT reason=$reason permittedAfter=$permittedAfterClear " +
                    "aliasStateAfter=$aliasStateAfter success=true"
            )
            true
        } catch (error: Exception) {
            // Roll back partial cleanup so an interrupted UNLOCK cannot strand the device
            // without its HOME recovery alias or Lock Task authorization.
            val restored = runCatching { configureKiosk(context) }.getOrDefault(false)
            BootTrace.record(
                context,
                "KIOSK_CLEAR_ROLLBACK reason=$reason restored=$restored " +
                    "permittedNow=${manager.isLockTaskPermitted(context.packageName)} " +
                    "aliasStateNow=${context.packageManager.getComponentEnabledSetting(managedHome)} " +
                    "error=${error.javaClass.simpleName}"
            )
            android.util.Log.e("CredixcelKiosk", "clearKioskConfiguration rolled back reason=$reason", error)
            false
        }
    }
'''
device = device[:start] + replacement + device[end:]
device = device.replace('package=\${context.packageName}', 'package=${context.packageName}')
device = device.replace('type=\${error.javaClass.simpleName}', 'type=${error.javaClass.simpleName}')
device_path.write_text(device, encoding="utf-8")

main = main_path.read_text(encoding="utf-8")
main = main.replace('protectionActive=\\${prefs.protectionActive}', 'protectionActive=${prefs.protectionActive}')
main_path.write_text(main, encoding="utf-8")

gradle = gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r10"' not in gradle or "versionCode = 58" not in gradle:
    raise SystemExit("Expected exact r10 base version 1.4.9-r10 / code 58")
gradle = gradle.replace('versionName = "1.4.9-r10"', 'versionName = "1.4.9-r11"', 1)
gradle = gradle.replace("versionCode = 58", "versionCode = 59", 1)
gradle_path.write_text(gradle, encoding="utf-8")

print("PASS: r11 transactional kiosk cleanup, rollback, HOME alias-first recovery, corrected trace, versionCode 59")
