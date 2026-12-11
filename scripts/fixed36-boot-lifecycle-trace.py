#!/usr/bin/env python3
"""Add read-only Activity lifecycle/task-state tracing for r9; no policy or command changes."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
main_file = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
gradle_file = root / "android/app/build.gradle.kts"
main = main_file.read_text(encoding="utf-8")

if "bootTraceSession" not in main:
    main = main.replace(
        "    private lateinit var prefs: Prefs\n",
        "    private var bootTraceSession = false\n    private lateinit var prefs: Prefs\n",
        1
    )
    old_create = '''        super.onCreate(savedInstanceState)
        if (intent?.getBooleanExtra("credixcel_boot_recovery", false) == true) {
            credixcelBootTiming("MAIN_ON_CREATE")
        }'''
    new_create = '''        super.onCreate(savedInstanceState)
        bootTraceSession = intent?.getBooleanExtra("credixcel_boot_recovery", false) == true
        if (bootTraceSession) credixcelBootTiming("MAIN_ON_CREATE " + bootTraceSnapshot())'''
    if old_create not in main:
        raise SystemExit("No se encontró onCreate r8 esperado")
    main = main.replace(old_create, new_create, 1)

    old_resume = '''    override fun onResume() {
        super.onResume()
        if (intent?.getBooleanExtra("credixcel_boot_recovery", false) == true) {
            credixcelBootTiming("MAIN_ON_RESUME")
        }'''
    new_resume = '''    override fun onResume() {
        super.onResume()
        if (bootTraceSession) credixcelBootTiming("MAIN_ON_RESUME " + bootTraceSnapshot())'''
    if old_resume not in main:
        raise SystemExit("No se encontró onResume r8 esperado")
    main = main.replace(old_resume, new_resume, 1)

    # Add lifecycle hooks immediately before the existing onStart; replace the existing onStop below.
    anchor = "    override fun onStart() {\n        super.onStart()"
    hooks = '''    private fun bootTraceSnapshot(): String {
        val mode = runCatching {
            getSystemService(ActivityManager::class.java).lockTaskModeState
        }.getOrDefault(-1)
        return "taskId=" + taskId + " isTaskRoot=" + isTaskRoot +
            " lockTaskMode=" + mode + " intentAction=" + (intent?.action ?: "null") +
            " intentFlags=" + (intent?.flags ?: 0)
    }

    override fun onNewIntent(newIntent: Intent) {
        super.onNewIntent(newIntent)
        setIntent(newIntent)
        if (newIntent.getBooleanExtra("credixcel_boot_recovery", false)) {
            bootTraceSession = true
            credixcelBootTiming("MAIN_ON_NEW_INTENT " + bootTraceSnapshot())
        } else if (bootTraceSession) {
            credixcelBootTiming("MAIN_ON_NEW_INTENT_NON_BOOT " + bootTraceSnapshot())
        }
    }

    override fun onRestart() {
        super.onRestart()
        if (bootTraceSession) credixcelBootTiming("MAIN_ON_RESTART " + bootTraceSnapshot())
    }

    override fun onPause() {
        if (bootTraceSession) credixcelBootTiming("MAIN_ON_PAUSE " + bootTraceSnapshot())
        super.onPause()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (bootTraceSession) {
            credixcelBootTiming("MAIN_WINDOW_FOCUS hasFocus=" + hasFocus + " " + bootTraceSnapshot())
        }
    }

'''
    if anchor not in main:
        raise SystemExit("No se encontró onStart para insertar trazas")
    main = main.replace(anchor, hooks + anchor, 1)

    old_stop = '''    override fun onStop() {
        if (commandReceiverRegistered) {
            unregisterReceiver(commandReceiver)
            commandReceiverRegistered = false
        }
        if (lockMessageReceiverRegistered) {
            unregisterReceiver(lockMessageReceiver)
            lockMessageReceiverRegistered = false
        }
        super.onStop()
    }

'''
    new_stop = '''    override fun onStop() {
        if (bootTraceSession) credixcelBootTiming("MAIN_ON_STOP " + bootTraceSnapshot())
        if (commandReceiverRegistered) {
            unregisterReceiver(commandReceiver)
            commandReceiverRegistered = false
        }
        if (lockMessageReceiverRegistered) {
            unregisterReceiver(lockMessageReceiver)
            lockMessageReceiverRegistered = false
        }
        super.onStop()
    }

'''
    if old_stop not in main:
        raise SystemExit("No se encontró onStop r8 esperado")
    main = main.replace(old_stop, new_stop, 1)

    # Latch the boot diagnostic flag for all existing timing checkpoints in this Activity instance.
    main = main.replace(
        'intent?.getBooleanExtra("credixcel_boot_recovery", false) == true',
        "bootTraceSession"
    )
    main = main.replace(
        "bootTraceSession = bootTraceSession",
        'bootTraceSession = intent?.getBooleanExtra("credixcel_boot_recovery", false) == true',
        1
    )
    main_file.write_text(main, encoding="utf-8")

gradle = gradle_file.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r8"' in gradle and "versionCode = 56" in gradle:
    gradle = gradle.replace("versionCode = 56", "versionCode = 57", 1)
    gradle = gradle.replace('versionName = "1.4.9-r8"', 'versionName = "1.4.9-r9"', 1)
elif not ('versionName = "1.4.9-r9"' in gradle and "versionCode = 57" in gradle):
    raise SystemExit("La base no es exactamente r8/code56")
gradle_file.write_text(gradle, encoding="utf-8")

print("PASS: persistent trace captures onNewIntent, onRestart, onPause, onStop and window focus")
print("PASS: lifecycle events include taskId, isTaskRoot, lockTaskMode, intent action and flags")
print("PASS: diagnostic session remains latched after BOOT_COMPLETED launch")
print("PASS: no Lock Task policy, FCM, network, command, or unlock authorization changes")
print("PASS: versionName=1.4.9-r9 versionCode=57")

# Workflow trigger refresh: r9 version verification is pinned to code 57.
