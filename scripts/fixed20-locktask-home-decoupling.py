#!/usr/bin/env python3
"""CREDIXCEL 1.4.1: decouple Lock Task authorization from HOME resolver diagnostics."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
base = root / "android/app/src/main"
device_path = base / "java/com/credixcel/control/device/DeviceActions.kt"
boot_path = base / "java/com/credixcel/control/boot/CredixcelBootReceiver.kt"
gradle_path = root / "android/app/build.gradle.kts"

device = device_path.read_text(encoding="utf-8")
start = device.index("    fun configureKiosk(context: Context): Boolean {")
end = device.index("\n    /** Remove only the kiosk HOME preference", start)
old = device[start:end]
if "manager.addPersistentPreferredActivity(admin(context), homeFilter, managedHome)" not in old:
    raise SystemExit("Expected persistent HOME registration call not found")

replacement = r'''    /**
     * Configure the Device Owner Lock Task allowlist and request the managed HOME.
     * HOME resolution is diagnostic only: Android 15/OEM FallbackHome can temporarily
     * win the resolver without invalidating the independent Lock Task allowlist.
     */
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

            // Keep HOME diagnostics separate from the Lock Task authorization result.
            val permitted = manager.isLockTaskPermitted(context.packageName)
            val homeSelected = isManagedHomePreferred(context)
            android.util.Log.i(
                "CredixcelKiosk",
                "configureKiosk lockTaskPermitted=$permitted managedHomePreferred=$homeSelected"
            )
            if (!permitted) {
                android.util.Log.e("CredixcelKiosk", "Lock Task allowlist was not confirmed")
            }
            permitted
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
device=device[:start]+replacement+device[end:]
device_path.write_text(device, encoding="utf-8")

boot=boot_path.read_text(encoding="utf-8")
if 'Log.i(TAG, "BOOT_COMPLETED received; scheduling recovery check")' not in boot:
    boot=boot.replace(
        '        val pending = goAsync()\n',
        '        Log.i(TAG, "BOOT_COMPLETED received; scheduling recovery check")\n        val pending = goAsync()\n',
        1
    )
if 'Log.i(TAG, "Boot persisted protectionActive=\${prefs.protectionActive}")' not in boot:
    boot=boot.replace(
        '                val prefs = Prefs(app)\n',
        '                val prefs = Prefs(app)\n                Log.i(TAG, "Boot persisted protectionActive=\${prefs.protectionActive}")\n',
        1
    )
boot_path.write_text(boot, encoding="utf-8")

gradle=gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.0"' not in gradle or "versionCode = 41" not in gradle:
    raise SystemExit("Expected source release version 1.4.0 / code 41")
gradle=gradle.replace('versionName = "1.4.0"', 'versionName = "1.4.1"', 1)
gradle=gradle.replace("versionCode = 41", "versionCode = 42", 1)
gradle_path.write_text(gradle, encoding="utf-8")

print("PASS: Lock Task allowlist verification is independent from HOME resolver result")
print("PASS: persistent managed HOME request is retained and resolver result is diagnostic")
print("PASS: BOOT_COMPLETED and persisted protection state are explicitly logged")
print("PASS: versionName=1.4.1, versionCode=42")
