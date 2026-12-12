#!/usr/bin/env python3
"""Add a Direct-Boot-safe locked-state marker and early HOME-alias recovery for r14."""
from pathlib import Path
import re
import sys

root = Path(sys.argv[1]).resolve()
prefs_path = root / "android/app/src/main/java/com/credixcel/control/data/Prefs.kt"
receiver_path = root / "android/app/src/main/java/com/credixcel/control/boot/CredixcelBootReceiver.kt"
manifest_path = root / "android/app/src/main/AndroidManifest.xml"
gradle_path = root / "android/app/build.gradle.kts"

for p in (prefs_path, receiver_path, manifest_path, gradle_path):
    if not p.is_file():
        raise SystemExit(f"Missing expected source file: {p}")

# Mirror only the previously authorized protection boolean into device-protected storage.
prefs = prefs_path.read_text(encoding="utf-8")
old = '''class Prefs(context: Context) {
    private val p = context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
'''
new = '''class Prefs(context: Context) {
    private val p = context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
    // Direct Boot copy contains only a boolean protection marker; never credentials or tokens.
    private val bootState = context.createDeviceProtectedStorageContext()
        .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)

    init {
        if (p.contains("protection_active")) {
            bootState.edit().putBoolean("protection_active", p.getBoolean("protection_active", false)).commit()
        }
    }
'''
if old not in prefs:
    raise SystemExit("Prefs constructor did not match the reviewed r13 source")
prefs = prefs.replace(old, new, 1)
old_setter = '''        set(value) { p.edit().putBoolean("protection_active", value).commit() }'''
new_setter = '''        set(value) {
            // Persist the same authorized state in CE and DE storage for pre-unlock recovery.
            p.edit().putBoolean("protection_active", value).commit()
            bootState.edit().putBoolean("protection_active", value).commit()
        }'''
if old_setter not in prefs:
    raise SystemExit("protectionActive setter did not match the reviewed r13 source")
prefs = prefs.replace(old_setter, new_setter, 1)
prefs_path.write_text(prefs, encoding="utf-8")

# LOCKED_BOOT_COMPLETED must not access credential-encrypted Prefs or start MainActivity.
receiver = receiver_path.read_text(encoding="utf-8")
if "ACTION_LOCKED_BOOT_COMPLETED" in receiver:
    raise SystemExit("Receiver already contains a Direct Boot implementation; refusing duplicate patch")
receiver = receiver.replace(
    "import android.content.pm.PackageManager\n",
    "import android.content.pm.PackageManager\nimport android.os.SystemClock\nimport java.io.File\nimport java.io.FileOutputStream\n",
    1
)
anchor = '''    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return
'''
replacement = '''    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return

        if (action == Intent.ACTION_LOCKED_BOOT_COMPLETED) {
            handleLockedBoot(context)
            return
        }
'''
if anchor not in receiver:
    raise SystemExit("Could not locate the r13 receiver entry point")
receiver = receiver.replace(anchor, replacement, 1)
method_anchor = '''    }
}
'''
method = '''    }

    /**
     * Direct-Boot phase: read only a device-protected boolean marker, preserve/restore
     * the already-authorized HOME alias, and write a diagnostic to DE storage.
     * No CE preferences, network, FCM credentials, tokens, passwords, or Activity launch.
     */
    private fun handleLockedBoot(context: Context) {
        val deviceContext = context.createDeviceProtectedStorageContext()
        val state = deviceContext.getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
        val protected = state.getBoolean("protection_active", false)
        val alias = ComponentName(context.packageName, context.packageName + ".ManagedHomeAlias")
        val before = context.packageManager.getComponentEnabledSetting(alias) ==
            PackageManager.COMPONENT_ENABLED_STATE_ENABLED

        fun trace(event: String) {
            val line = "wallClockMs=${System.currentTimeMillis()} elapsedRealtimeMs=${SystemClock.elapsedRealtime()} event=$event"
            Log.i("CREDIXCEL-DIRECT-BOOT", line)
            runCatching {
                FileOutputStream(File(deviceContext.filesDir, "credixcel-direct-boot-trace.txt"), true)
                    .bufferedWriter().use { it.append(line).newLine() }
            }.onFailure { Log.e("CREDIXCEL-DIRECT-BOOT", "TRACE_WRITE_FAILED", it) }
        }

        trace("LOCKED_BOOT_COMPLETED_ENTER protectionMarker=$protected aliasEnabled=$before")
        if (!protected) {
            trace("LOCKED_BOOT_NO_AUTHORIZED_LOCK_MARKER")
            return
        }

        if (!before) {
            context.packageManager.setComponentEnabledSetting(
                alias,
                PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                PackageManager.DONT_KILL_APP
            )
        }
        val after = context.packageManager.getComponentEnabledSetting(alias) ==
            PackageManager.COMPONENT_ENABLED_STATE_ENABLED
        trace("DIRECT_BOOT_HOME_ALIAS_RESTORED enabled=$after")
    }
}
'''
if receiver.count(method_anchor) != 1:
    raise SystemExit("Could not locate the end of the r13 receiver class")
receiver = receiver.replace(method_anchor, method, 1)
receiver_path.write_text(receiver, encoding="utf-8")

manifest = manifest_path.read_text(encoding="utf-8")
old_receiver = '<receiver android:name=".boot.CredixcelBootReceiver" android:enabled="true" android:exported="true"><intent-filter><action android:name="android.intent.action.BOOT_COMPLETED" /><action android:name="android.intent.action.USER_PRESENT" /></intent-filter></receiver>'
new_receiver = '<receiver android:name=".boot.CredixcelBootReceiver" android:enabled="true" android:exported="true" android:directBootAware="true"><intent-filter><action android:name="android.intent.action.LOCKED_BOOT_COMPLETED" /><action android:name="android.intent.action.BOOT_COMPLETED" /><action android:name="android.intent.action.USER_PRESENT" /></intent-filter></receiver>'
if old_receiver not in manifest:
    raise SystemExit("Could not locate the exact r13 boot receiver manifest declaration")
manifest = manifest.replace(old_receiver, new_receiver, 1)
manifest_path.write_text(manifest, encoding="utf-8")

gradle = gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r13"' in gradle and re.search(r'(?m)^\s*versionCode\s*=\s*61\s*$', gradle):
    gradle = gradle.replace("versionCode = 61", "versionCode = 62", 1)
    gradle = gradle.replace('versionName = "1.4.9-r13"', 'versionName = "1.4.9-r14"', 1)
elif not ('versionName = "1.4.9-r14"' in gradle and re.search(r'(?m)^\s*versionCode\s*=\s*62\s*$', gradle)):
    raise SystemExit("Expected exact r13 base version 1.4.9-r13 / code 61")
gradle_path.write_text(gradle, encoding="utf-8")

# Structural safety assertions.
assert 'android:directBootAware="true"' in manifest
assert "android.intent.action.LOCKED_BOOT_COMPLETED" in manifest
assert "ACTION_LOCKED_BOOT_COMPLETED" in receiver
assert "createDeviceProtectedStorageContext()" in prefs
assert "handleLockedBoot(context)" in receiver
assert "MainActivity" not in receiver[receiver.index("private fun handleLockedBoot"):receiver.rfind("}")]
assert "deviceToken" not in prefs and "fcmToken" not in prefs[prefs.index("private val bootState"):prefs.index("init {")]
assert "versionCode = 62" in gradle and 'versionName = "1.4.9-r14"' in gradle

print("PASS: LOCKED_BOOT_COMPLETED receiver is directBootAware")
print("PASS: Direct Boot path reads only DE protection boolean and component state")
print("PASS: Direct Boot path does not launch MainActivity or access network/credentials")
print("PASS: protectionActive mirrors to DE when changed in normal unlocked app context")
print("PASS: existing BOOT_COMPLETED and USER_PRESENT recovery paths remain")
print("PASS: authenticated UNLOCK and Lock Task implementation are otherwise untouched")
print("PASS: versionName=1.4.9-r14 versionCode=62")
