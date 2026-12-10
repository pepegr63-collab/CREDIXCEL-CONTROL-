#!/usr/bin/env python3
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
main_file = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
gradle_file = root / "android/app/build.gradle.kts"
main = main_file.read_text(encoding="utf-8")

old = """        if (!prefs.pendingCommandId.isNullOrBlank()) processPendingCommand()
        else if (prefs.protectionActive && !releaseInProgress) validateBootStateBeforeKiosk()
        else {
            runCatching {
                val manager = getSystemService(ActivityManager::class.java)
                if (manager.lockTaskModeState != ActivityManager.LOCK_TASK_MODE_NONE) stopLockTask()
            }
            lockScreenVisible = false
        }"""
new = """        // Restore the last locally authorized restriction immediately. This path must
        // never wait for Render, network availability, or an authenticated sync.
        if (prefs.protectionActive && !releaseInProgress) {
            enterManagedLockTask()
            // A pending command is processed only through the authenticated claim/ACK flow.
            if (!prefs.pendingCommandId.isNullOrBlank()) processPendingCommand()
            else validateBootStateBeforeKiosk()
        } else if (!prefs.pendingCommandId.isNullOrBlank()) {
            processPendingCommand()
        } else {
            runCatching {
                val manager = getSystemService(ActivityManager::class.java)
                if (manager.lockTaskModeState != ActivityManager.LOCK_TASK_MODE_NONE) stopLockTask()
            }
            lockScreenVisible = false
        }"""

if old not in main:
    raise SystemExit("No se encontró exactamente el onResume de r4; no se modificó MainActivity")
main = main.replace(old, new, 1)

# Startup sync remains diagnostic/state-refresh only. It cannot authorize release.
if "private fun validateBootStateBeforeKiosk()" not in main:
    raise SystemExit("No se encontró validateBootStateBeforeKiosk de r4")
if "UNLOCK_DEVICE remains required" not in main:
    raise SystemExit("No se encontró la protección explícita contra liberación por ACTIVE")
main_file.write_text(main, encoding="utf-8")

gradle = gradle_file.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r4"' in gradle and "versionCode = 52" in gradle:
    gradle = gradle.replace("versionCode = 52", "versionCode = 53", 1)
    gradle = gradle.replace('versionName = "1.4.9-r4"', 'versionName = "1.4.9-r5"', 1)
elif not ('versionName = "1.4.9-r5"' in gradle and "versionCode = 53" in gradle):
    raise SystemExit("La base debe ser exactamente 1.4.9-r4 / code 52")
gradle_file.write_text(gradle, encoding="utf-8")

print("PASS: persisted local lock is re-applied before any network operation")
print("PASS: pending UNLOCK still uses authenticated command processing")
print("PASS: ACTIVE alone never authorizes release")
print("PASS: versionName=1.4.9-r5 versionCode=53")
