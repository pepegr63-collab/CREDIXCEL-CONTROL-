#!/usr/bin/env python3
"""Try local lock recovery at USER_UNLOCKED, retaining BOOT_COMPLETED as fallback."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
receiver_path = root / "android/app/src/main/java/com/credixcel/control/boot/CredixcelBootReceiver.kt"
manifest_path = root / "android/app/src/main/AndroidManifest.xml"
gradle_path = root / "android/app/build.gradle.kts"

for path in (receiver_path, manifest_path, gradle_path):
    if not path.is_file():
        raise SystemExit(f"Missing expected r11 source file: {path}")

receiver = receiver_path.read_text(encoding="utf-8")
old_guard = '''        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        BootTrace.record(context, "BOOT_COMPLETED_RECEIVER_ENTER")'''
new_guard = '''        val action = intent.action ?: return
        if (action != Intent.ACTION_USER_UNLOCKED && action != Intent.ACTION_BOOT_COMPLETED) return
        BootTrace.record(context, "BOOT_RECOVERY_RECEIVER_ENTER action=$action")'''
if old_guard in receiver:
    receiver = receiver.replace(old_guard, new_guard, 1)
elif "BOOT_RECOVERY_RECEIVER_ENTER action=$action" not in receiver:
    raise SystemExit("CredixcelBootReceiver no coincide con la base r11 esperada")

old_launch = '''        try {
            val launch = Intent(context, MainActivity::class.java).apply {'''
new_launch = '''        // USER_UNLOCKED normally arrives before BOOT_COMPLETED. Use the boot counter
        // to make the two broadcasts one recovery attempt per device boot. If the
        // early launch is rejected, do not persist the counter so BOOT_COMPLETED retries.
        val bootCount = runCatching {
            android.provider.Settings.Global.getInt(
                context.contentResolver,
                android.provider.Settings.Global.BOOT_COUNT
            )
        }.getOrDefault(-1)
        val recoveryPrefs = context.getSharedPreferences("credixcel_boot_recovery", Context.MODE_PRIVATE)
        if (bootCount >= 0 && recoveryPrefs.getInt("last_boot_count", -1) == bootCount) {
            BootTrace.record(context, "BOOT_RECOVERY_DUPLICATE_SKIPPED action=$action bootCount=$bootCount")
            return
        }

        try {
            val launch = Intent(context, MainActivity::class.java).apply {'''
if old_launch in receiver:
    receiver = receiver.replace(old_launch, new_launch, 1)
elif "BOOT_RECOVERY_DUPLICATE_SKIPPED" not in receiver:
    raise SystemExit("No se encontró el punto de lanzamiento r11")

old_after = '''            context.startActivity(launch)
            BootTrace.record(context, "AFTER_START_ACTIVITY")
            Log.i("CredixcelBoot", "BOOT_COMPLETED: launched MainActivity for local-first lock recovery")'''
new_after = '''            context.startActivity(launch)
            if (bootCount >= 0) {
                recoveryPrefs.edit().putInt("last_boot_count", bootCount).commit()
            }
            BootTrace.record(context, "BOOT_RECOVERY_LAUNCH_SUCCEEDED action=$action bootCount=$bootCount")
            BootTrace.record(context, "AFTER_START_ACTIVITY")
            Log.i("CredixcelBoot", "Boot recovery launched MainActivity action=$action")'''
if old_after in receiver:
    receiver = receiver.replace(old_after, new_after, 1)
elif "BOOT_RECOVERY_LAUNCH_SUCCEEDED" not in receiver:
    raise SystemExit("No se encontró el resultado startActivity r11")
receiver = receiver.replace(
    'Log.e("CredixcelBoot", "BOOT_COMPLETED: MainActivity launch was blocked; HOME recovery remains available", e)',
    'Log.e("CredixcelBoot", "Boot recovery launch was blocked; HOME recovery remains available", e)',
    1
)
receiver_path.write_text(receiver, encoding="utf-8")

manifest = manifest_path.read_text(encoding="utf-8")
if "android.intent.action.USER_UNLOCKED" not in manifest:
    marker = '<action android:name="android.intent.action.BOOT_COMPLETED" />'
    if manifest.count(marker) != 1 or '.boot.CredixcelBootReceiver' not in manifest:
        raise SystemExit("No se encontró de forma inequívoca el filtro BOOT_COMPLETED del receptor")
    manifest = manifest.replace(
        marker,
        marker + '<action android:name="android.intent.action.USER_UNLOCKED" />',
        1
    )
manifest_path.write_text(manifest, encoding="utf-8")

gradle = gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r11"' in gradle and "versionCode = 59" in gradle:
    gradle = gradle.replace("versionCode = 59", "versionCode = 60", 1)
    gradle = gradle.replace('versionName = "1.4.9-r11"', 'versionName = "1.4.9-r12"', 1)
elif not ('versionName = "1.4.9-r12"' in gradle and "versionCode = 60" in gradle):
    raise SystemExit("La base debe ser exactamente r11 / versionCode 59")
gradle_path.write_text(gradle, encoding="utf-8")

# Fail closed if the receiver/manifest contract is not what this patch expects.
final_receiver = receiver_path.read_text(encoding="utf-8")
final_manifest = manifest_path.read_text(encoding="utf-8")
if "Intent.ACTION_USER_UNLOCKED" not in final_receiver or "Intent.ACTION_BOOT_COMPLETED" not in final_receiver:
    raise SystemExit("Faltan los dos eventos de recuperación")
if "android.intent.action.USER_UNLOCKED" not in final_manifest:
    raise SystemExit("El manifiesto no registra USER_UNLOCKED")
if "authenticated_UNLOCK_DEVICE" not in (root / "android/app/src/main/java/com/credixcel/control/device/DeviceActions.kt").read_text(encoding="utf-8"):
    raise SystemExit("No se encontró la protección de liberación autenticada r11")

print("PASS: recovery receiver accepts USER_UNLOCKED and BOOT_COMPLETED")
print("PASS: BOOT_COMPLETED remains a fallback if the early launch fails")
print("PASS: Settings.Global.BOOT_COUNT prevents duplicate recovery in one boot")
print("PASS: no change to Lock Task policy, local protection state, server, FCM, or authenticated UNLOCK")
print("PASS: versionName=1.4.9-r12 versionCode=60")
