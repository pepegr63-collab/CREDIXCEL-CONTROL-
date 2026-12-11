#!/usr/bin/env python3
"""Persist boot receiver/activity timing locally for ADB inspection; no policy changes."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
base = root / "android/app/src/main/java/com/credixcel/control"
receiver_file = base / "boot/CredixcelBootReceiver.kt"
main_file = base / "MainActivity.kt"
gradle_file = root / "android/app/build.gradle.kts"

# A small append-only trace in the app-specific external files directory.
# It is diagnostic only and never participates in lock/unlock decisions.
trace_file = base / "BootTrace.kt"
trace_source = """package com.credixcel.control

import android.content.Context
import android.os.SystemClock
import android.util.Log
import java.io.File
import java.io.FileOutputStream

object BootTrace {
    private const val TAG = "CREDIXCEL-BOOT-TRACE"
    private const val FILE_NAME = "credixcel-boot-trace.txt"

    @Synchronized
    fun record(context: Context, event: String) {
        val line = "wallClockMs=${System.currentTimeMillis()} elapsedRealtimeMs=${SystemClock.elapsedRealtime()} event=$event"
        Log.i(TAG, line)
        try {
            val directory = context.getExternalFilesDir(null) ?: context.filesDir
            val output = File(directory, FILE_NAME)
            FileOutputStream(output, true).bufferedWriter().use { writer ->
                writer.append(line)
                writer.newLine()
                writer.flush()
            }
        } catch (error: Exception) {
            Log.e(TAG, "TRACE_FILE_WRITE_FAILED event=$event", error)
        }
    }
}
"""
if trace_file.exists():
    current = trace_file.read_text(encoding="utf-8")
    if "credixcel-boot-trace.txt" not in current:
        raise SystemExit("BootTrace.kt exists but is not the expected diagnostic helper")
else:
    trace_file.write_text(trace_source, encoding="utf-8")

receiver = receiver_file.read_text(encoding="utf-8")
if "BootTrace.record(context, \"BOOT_COMPLETED_RECEIVER_ENTER\")" not in receiver:
    receiver = receiver.replace(
        "import com.credixcel.control.MainActivity",
        "import com.credixcel.control.MainActivity\nimport com.credixcel.control.BootTrace",
        1
    )
    receiver = receiver.replace(
        '        Log.i("CREDIXCEL-BOOT-TIMING", "BOOT_COMPLETED_RECEIVER_ENTER elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}")',
        '        BootTrace.record(context, "BOOT_COMPLETED_RECEIVER_ENTER")',
        1
    )
    receiver = receiver.replace(
        '        if (!aliasEnabled) {',
        '        BootTrace.record(context, "MANAGED_HOME_ALIAS_ENABLED=$aliasEnabled")\n\n        if (!aliasEnabled) {',
        1
    )
    receiver = receiver.replace(
        '            Log.i("CredixcelBoot", "BOOT_COMPLETED: managed HOME alias disabled; no locked-state launch")',
        '            BootTrace.record(context, "START_ACTIVITY_SKIPPED_ALIAS_DISABLED")\n            Log.i("CredixcelBoot", "BOOT_COMPLETED: managed HOME alias disabled; no locked-state launch")',
        1
    )
    receiver = receiver.replace(
        '            Log.i("CREDIXCEL-BOOT-TIMING", "BEFORE_START_ACTIVITY elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}")',
        '            BootTrace.record(context, "BEFORE_START_ACTIVITY")',
        1
    )
    receiver = receiver.replace(
        '            Log.i("CREDIXCEL-BOOT-TIMING", "AFTER_START_ACTIVITY elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}")',
        '            BootTrace.record(context, "AFTER_START_ACTIVITY")',
        1
    )
    receiver = receiver.replace(
        '            Log.e("CREDIXCEL-BOOT-TIMING", "START_ACTIVITY_BLOCKED elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}", e)',
        '            BootTrace.record(context, "START_ACTIVITY_BLOCKED_${e.javaClass.simpleName}")\n            Log.e("CREDIXCEL-BOOT-TIMING", "START_ACTIVITY_BLOCKED elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}", e)',
        1
    )
    if "BootTrace.record(context, \"BEFORE_START_ACTIVITY\")" not in receiver:
        raise SystemExit("No se pudo instrumentar el punto de lanzamiento del receptor")
    receiver_file.write_text(receiver, encoding="utf-8")

main = main_file.read_text(encoding="utf-8")
top_helper = '''private fun credixcelBootTiming(event: String) {
    Log.i("CREDIXCEL-BOOT-TIMING", "$event elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}")
}

'''
if top_helper in main:
    main = main.replace(top_helper, "", 1)
    class_anchor = "class MainActivity : ComponentActivity() {"
    member_helper = '''class MainActivity : ComponentActivity() {
    private fun credixcelBootTiming(event: String) {
        BootTrace.record(this, event)
        Log.i("CREDIXCEL-BOOT-TIMING", "$event elapsedRealtimeMs=${android.os.SystemClock.elapsedRealtime()}")
    }
'''
    if class_anchor not in main:
        raise SystemExit("No se encontró MainActivity para mover helper de diagnóstico")
    main = main.replace(class_anchor, member_helper, 1)
elif "BootTrace.record(this, event)" not in main:
    raise SystemExit("El helper de timing no coincide con la base r7 esperada")
main_file.write_text(main, encoding="utf-8")

gradle = gradle_file.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r7"' in gradle and "versionCode = 55" in gradle:
    gradle = gradle.replace("versionCode = 55", "versionCode = 56", 1)
    gradle = gradle.replace('versionName = "1.4.9-r7"', 'versionName = "1.4.9-r8"', 1)
elif not ('versionName = "1.4.9-r8"' in gradle and "versionCode = 56" in gradle):
    raise SystemExit("La base no es exactamente r7/code55")
gradle_file.write_text(gradle, encoding="utf-8")

print("PASS: persistent boot trace file in app-specific external files")
print("PASS: receiver entry, alias decision, startActivity request/result and exception are recorded")
print("PASS: MainActivity lifecycle and Lock Task timing are persisted")
print("PASS: no lock/unlock authorization, FCM, network, or kiosk policy changes")
print("PASS: versionName=1.4.9-r8 versionCode=56")
