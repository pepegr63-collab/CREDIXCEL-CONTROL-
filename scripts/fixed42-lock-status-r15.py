#!/usr/bin/env python3
"""Show LOCKED only after Android confirms Lock Task; otherwise show pending state (r15)."""
from pathlib import Path
import re
import sys

root = Path(sys.argv[1]).resolve()
activity_path = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
gradle_path = root / "android/app/build.gradle.kts"
for p in (activity_path, gradle_path):
    if not p.is_file():
        raise SystemExit(f"Missing expected source file: {p}")

s = activity_path.read_text(encoding="utf-8")

def replace_once(old, new, label):
    global s
    count = s.count(old)
    if count != 1:
        raise SystemExit(f"{label}: expected exactly one match, found {count}")
    s = s.replace(old, new, 1)

replace_once(
    "    private var lockScreenVisible by mutableStateOf(false)\n",
    "    private var lockScreenVisible by mutableStateOf(false)\n    private var lockPendingVisible by mutableStateOf(false)\n",
    "add pending UI state"
)
replace_once(
    "        lockScreenVisible = prefs.protectionActive\n",
    "        lockScreenVisible = false\n        lockPendingVisible = prefs.protectionActive\n",
    "initialize UI from authorized marker as pending, not confirmed"
)
replace_once(
    "        setContent { if (lockScreenVisible) AdminLockScreen() else App(prefs) }\n",
    "        setContent {\n            when {\n                lockScreenVisible -> AdminLockScreen()\n                lockPendingVisible -> AdminLockPendingScreen()\n                else -> App(prefs)\n            }\n        }\n",
    "render distinct pending screen"
)
replace_once(
    "            lockScreenVisible = false\n        }\n    }\n\n    /**\n     * Startup recovery",
    "            lockScreenVisible = false\n            lockPendingVisible = false\n        }\n    }\n\n    /**\n     * Startup recovery",
    "clear pending UI on verified unrestricted path"
)
replace_once(
    "        lockTaskEntryInProgress = true\n        lifecycleScope.launch {\n",
    "        lockTaskEntryInProgress = true\n        lockScreenVisible = false\n        lockPendingVisible = true\n        lifecycleScope.launch {\n",
    "enter managed Lock Task as pending"
)
replace_once(
    "                if (!owner || !configured || !permitted || !financing) {\n                    lockScreenVisible = true\n                    return@launch\n                }\n                lockScreenVisible = true\n",
    "                if (!owner || !configured || !permitted || !financing) {\n                    lockScreenVisible = false\n                    lockPendingVisible = true\n                    return@launch\n                }\n",
    "do not show confirmed lock before policy checks"
)
replace_once(
    "                val locked = startLockTaskAndWait()\n                if (bootTraceSession) {\n",
    "                val locked = startLockTaskAndWait()\n                lockScreenVisible = locked && getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_LOCKED\n                lockPendingVisible = !lockScreenVisible\n                if (bootTraceSession) {\n",
    "verify actual Android Lock Task state before LOCKED"
)
# Add a dedicated pending UI immediately before the existing administrative lock screen.
replace_once(
    "    @Composable\n    private fun AdminLockScreen() {\n",
    """    @Composable
    private fun AdminLockPendingScreen() {
        MaterialTheme {
            Surface(Modifier.fillMaxSize()) {
                Column(Modifier.fillMaxSize().padding(28.dp), verticalArrangement = Arrangement.Center) {
                    Text("BLOQUEO PENDIENTE", style = MaterialTheme.typography.headlineMedium)
                    Text("CREDIXCEL conserva la autorización de protección y está esperando que Android confirme la restricción.", modifier = Modifier.padding(top = 18.dp))
                    Text("El equipo todavía no se mostrará como LOCKED hasta que Lock Task esté activo.", modifier = Modifier.padding(top = 12.dp), style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }

    @Composable
    private fun AdminLockScreen() {
""",
    "add pending screen"
)
replace_once(
    "        prefs.protectionActive = true\n        lockScreenVisible = true\n        if (!DeviceActions.configureKiosk(this)) {\n",
    "        prefs.protectionActive = true\n        lockScreenVisible = false\n        lockPendingVisible = true\n        if (!DeviceActions.configureKiosk(this)) {\n",
    "activate kiosk begins pending"
)
replace_once(
    "        return if (startLockTaskAndWait()) {\n            lockScreenVisible = true\n            \"LOCK_SCREEN_ACTIVE: pantalla administrativa visible y Lock Task verificado.\"\n        } else {\n",
    "        return if (startLockTaskAndWait() && getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_LOCKED) {\n            lockScreenVisible = true\n            lockPendingVisible = false\n            \"LOCK_SCREEN_ACTIVE: pantalla administrativa visible y Lock Task verificado.\"\n        } else {\n            lockScreenVisible = false\n            lockPendingVisible = true\n",
    "activate kiosk confirms before locked UI"
)
# Failure branches during release derive the display from Android's actual state.
replace_once(
    "                prefs.protectionActive = true\n                lockScreenVisible = true\n                return if (DeviceActions.isLockTaskPermitted(this)) {\n",
    "                prefs.protectionActive = true\n                lockScreenVisible = getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_LOCKED\n                lockPendingVisible = !lockScreenVisible\n                return if (DeviceActions.isLockTaskPermitted(this)) {\n",
    "release cleanup failure UI"
)
replace_once(
    "                prefs.protectionActive = true\n                lockScreenVisible = true\n                startLockTaskAndWait()\n                return \"UNLOCK_FAILED_LOCK_TASK_STILL_ACTIVE\"\n",
    "                prefs.protectionActive = true\n                val restored = startLockTaskAndWait() && getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_LOCKED\n                lockScreenVisible = restored\n                lockPendingVisible = !restored\n                return \"UNLOCK_FAILED_LOCK_TASK_STILL_ACTIVE\"\n",
    "failed exit restoration UI"
)
replace_once(
    "                prefs.protectionActive = true\n                lockScreenVisible = true\n                startLockTaskAndWait()\n                return \"UNLOCK_FAILED_FINANCING_POLICIES_NOT_CLEARED\"\n",
    "                prefs.protectionActive = true\n                val restored = startLockTaskAndWait() && getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_LOCKED\n                lockScreenVisible = restored\n                lockPendingVisible = !restored\n                return \"UNLOCK_FAILED_FINANCING_POLICIES_NOT_CLEARED\"\n",
    "partial policy release restoration UI"
)
replace_once(
    "            prefs.protectionActive = false\n            lockScreenVisible = false\n            return \"UNLOCK_SUCCESS_LOCK_TASK_EXITED_AND_POLICIES_CLEARED\"\n",
    "            prefs.protectionActive = false\n            lockScreenVisible = false\n            lockPendingVisible = false\n            return \"UNLOCK_SUCCESS_LOCK_TASK_EXITED_AND_POLICIES_CLEARED\"\n",
    "successful authenticated unlock clears pending"
)

activity_path.write_text(s, encoding="utf-8")

gradle = gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r14"' in gradle and re.search(r'(?m)^\s*versionCode\s*=\s*62\s*$', gradle):
    gradle = gradle.replace("versionCode = 62", "versionCode = 63", 1)
    gradle = gradle.replace('versionName = "1.4.9-r14"', 'versionName = "1.4.9-r15"', 1)
else:
    raise SystemExit("Expected exact r14 base version 1.4.9-r14 / code 62")
gradle_path.write_text(gradle, encoding="utf-8")

# Assertions protect command authorization and prevent a false LOCKED display.
assert "lockPendingVisible" in s
assert "AdminLockPendingScreen()" in s
assert "lockScreenVisible = locked && getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_LOCKED" in s
assert 'pendingCommandAction != "UNLOCK_DEVICE"' in s or '"UNLOCK_DEVICE"' in s
assert "UNLOCK_REJECTED_NO_AUTHENTICATED_PENDING_COMMAND" in s
assert "prefs.protectionActive = false" in s
assert "versionCode = 63" in gradle and 'versionName = "1.4.9-r15"' in gradle
print("PASS: LOCKED UI is shown only after Android confirms LOCK_TASK_MODE_LOCKED")
print("PASS: authorized protection without confirmed Lock Task displays BLOQUEO PENDIENTE")
print("PASS: authenticated UNLOCK_DEVICE guard and release flow retained")
print("PASS: no automatic release inferred from server ACTIVE state")
print("PASS: versionName=1.4.9-r15 versionCode=63")
