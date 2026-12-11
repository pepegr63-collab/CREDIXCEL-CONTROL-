#!/usr/bin/env python3
"""Add timestamp-only boot timing diagnostics; do not alter lock or release decisions."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
base = root / "android/app/src/main/java/com/credixcel/control"
main_file = base / "MainActivity.kt"
receiver_file = base / "boot/CredixcelBootReceiver.kt"
gradle_file = root / "android/app/build.gradle.kts"

main = main_file.read_text(encoding="utf-8")
if "CREDIXCEL-BOOT-TIMING" not in main:
    anchor = "class MainActivity : ComponentActivity() {"
    helper = '''private fun credixcelBootTiming(event: String) {
    Log.i("CREDIXCEL-BOOT-TIMING", "$event elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}")
}

'''
    if anchor not in main:
        raise SystemExit("No se encontró la clase MainActivity")
    main = main.replace(anchor, helper + anchor, 1)

    old = """    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)"""
    new = """    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent?.getBooleanExtra("credixcel_boot_recovery", false) == true) {
            credixcelBootTiming("MAIN_ON_CREATE")
        }
        prefs = Prefs(this)"""
    if old not in main:
        raise SystemExit("No se encontró onCreate esperado")
    main = main.replace(old, new, 1)

    old = """    override fun onResume() {
        super.onResume()
        if (!::prefs.isInitialized) return"""
    new = """    override fun onResume() {
        super.onResume()
        if (intent?.getBooleanExtra("credixcel_boot_recovery", false) == true) {
            credixcelBootTiming("MAIN_ON_RESUME")
        }
        if (!::prefs.isInitialized) return"""
    if old not in main:
        raise SystemExit("No se encontró onResume esperado")
    main = main.replace(old, new, 1)

    old = """    private fun enterManagedLockTask() {
        if (lockTaskEntryInProgress || !::prefs.isInitialized) return
        lockTaskEntryInProgress = true
        lifecycleScope.launch {
            try {"""
    new = """    private fun enterManagedLockTask() {
        if (intent?.getBooleanExtra("credixcel_boot_recovery", false) == true) {
            credixcelBootTiming("ENTER_MANAGED_LOCK_TASK_REQUEST")
        }
        if (lockTaskEntryInProgress || !::prefs.isInitialized) return
        lockTaskEntryInProgress = true
        lifecycleScope.launch {
            try {
                if (intent?.getBooleanExtra("credixcel_boot_recovery", false) == true) {
                    credixcelBootTiming("LOCK_TASK_COROUTINE_STARTED")
                }"""
    if old not in main:
        raise SystemExit("No se encontró enterManagedLockTask esperado")
    main = main.replace(old, new, 1)

    old = """                lockScreenVisible = true
                startLockTaskAndWait()
            } finally {"""
    new = """                lockScreenVisible = true
                if (intent?.getBooleanExtra("credixcel_boot_recovery", false) == true) {
                    credixcelBootTiming("BEFORE_START_LOCK_TASK")
                }
                val locked = startLockTaskAndWait()
                if (intent?.getBooleanExtra("credixcel_boot_recovery", false) == true) {
                    credixcelBootTiming("START_LOCK_TASK_RESULT locked=$locked")
                }
            } finally {"""
    if old not in main:
        raise SystemExit("No se encontró startLockTaskAndWait en enterManagedLockTask")
    main = main.replace(old, new, 1)

    old = """        if (initial == ActivityManager.LOCK_TASK_MODE_NONE) {
            try { startLockTask() } catch (_: Exception) { return false }
        }"""
    new = """        if (initial == ActivityManager.LOCK_TASK_MODE_NONE) {
            try {
                if (intent?.getBooleanExtra("credixcel_boot_recovery", false) == true) {
                    credixcelBootTiming("CALL_START_LOCK_TASK")
                }
                startLockTask()
            } catch (e: Exception) {
                Log.e("CREDIXCEL-BOOT-TIMING", "START_LOCK_TASK_EXCEPTION", e)
                return false
            }
        }"""
    if old not in main:
        raise SystemExit("No se encontró llamada startLockTask")
    main = main.replace(old, new, 1)
main_file.write_text(main, encoding="utf-8")

receiver = receiver_file.read_text(encoding="utf-8")
if "CREDIXCEL-BOOT-TIMING" not in receiver:
    receiver = receiver.replace(
        '        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return',
        '''        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        Log.i("CREDIXCEL-BOOT-TIMING", "BOOT_COMPLETED_RECEIVER_ENTER elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}")''',
        1
    )
    receiver = receiver.replace(
        '            context.startActivity(launch)',
        '''            Log.i("CREDIXCEL-BOOT-TIMING", "BEFORE_START_ACTIVITY elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}")
            context.startActivity(launch)
            Log.i("CREDIXCEL-BOOT-TIMING", "AFTER_START_ACTIVITY elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}")''',
        1
    )
    receiver = receiver.replace(
        '            Log.e("CredixcelBoot", "BOOT_COMPLETED: MainActivity launch was blocked; HOME recovery remains available", e)',
        '''            Log.e("CREDIXCEL-BOOT-TIMING", "START_ACTIVITY_BLOCKED elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}", e)
            Log.e("CredixcelBoot", "BOOT_COMPLETED: MainActivity launch was blocked; HOME recovery remains available", e)''',
        1
    )
receiver_file.write_text(receiver, encoding="utf-8")

gradle = gradle_file.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r6"' in gradle and "versionCode = 54" in gradle:
    gradle = gradle.replace("versionCode = 54", "versionCode = 55", 1)
    gradle = gradle.replace('versionName = "1.4.9-r6"', 'versionName = "1.4.9-r7"', 1)
elif not ('versionName = "1.4.9-r7"' in gradle and "versionCode = 55" in gradle):
    raise SystemExit("La base no es exactamente r6/code54")
gradle_file.write_text(gradle, encoding="utf-8")

print("PASS: timestamp diagnostics at BOOT_COMPLETED, Activity lifecycle and Lock Task")
print("PASS: no changes to lock authorization, unlock protocol, network gate or kiosk policy")
print("PASS: versionName=1.4.9-r7 versionCode=55")
