#!/usr/bin/env python3
"""Use manifest-deliverable USER_PRESENT as the early post-unlock trigger; keep BOOT_COMPLETED fallback."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
receiver_path = root / "android/app/src/main/java/com/credixcel/control/boot/CredixcelBootReceiver.kt"
manifest_path = root / "android/app/src/main/AndroidManifest.xml"
gradle_path = root / "android/app/build.gradle.kts"

for path in (receiver_path, manifest_path, gradle_path):
    if not path.is_file():
        raise SystemExit(f"Missing expected Android source file: {path}")

receiver = receiver_path.read_text(encoding="utf-8")
old_guard = """        val action = intent.action ?: return
        if (action != Intent.ACTION_USER_UNLOCKED && action != Intent.ACTION_BOOT_COMPLETED) return
        BootTrace.record(context, "BOOT_RECOVERY_RECEIVER_ENTER action=$action")"""
new_guard = """        val action = intent.action ?: return
        if (action != Intent.ACTION_USER_PRESENT && action != Intent.ACTION_BOOT_COMPLETED) return
        BootTrace.record(context, "BOOT_RECOVERY_RECEIVER_ENTER action=$action")"""
if old_guard in receiver:
    receiver = receiver.replace(old_guard, new_guard, 1)
elif "Intent.ACTION_USER_PRESENT" not in receiver or "Intent.ACTION_BOOT_COMPLETED" not in receiver:
    raise SystemExit("Receiver does not match the expected r12 action guard")
receiver_path.write_text(receiver, encoding="utf-8")

manifest = manifest_path.read_text(encoding="utf-8")
if "android.intent.action.USER_UNLOCKED" in manifest:
    manifest = manifest.replace(
        '<action android:name="android.intent.action.USER_UNLOCKED" />',
        '<action android:name="android.intent.action.USER_PRESENT" />',
        1
    )
elif "android.intent.action.USER_PRESENT" not in manifest:
    marker = '<action android:name="android.intent.action.BOOT_COMPLETED" />'
    if manifest.count(marker) != 1 or '.boot.CredixcelBootReceiver' not in manifest:
        raise SystemExit("Could not locate the boot receiver intent filter unambiguously")
    manifest = manifest.replace(
        marker,
        marker + '<action android:name="android.intent.action.USER_PRESENT" />',
        1
    )
manifest_path.write_text(manifest, encoding="utf-8")

gradle = gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r12"' in gradle and "versionCode = 60" in gradle:
    gradle = gradle.replace("versionCode = 60", "versionCode = 61", 1)
    gradle = gradle.replace('versionName = "1.4.9-r12"', 'versionName = "1.4.9-r13"', 1)
elif not ('versionName = "1.4.9-r13"' in gradle and "versionCode = 61" in gradle):
    raise SystemExit("Expected exact r12 base version 1.4.9-r12 / code 60")
gradle_path.write_text(gradle, encoding="utf-8")

final_receiver = receiver_path.read_text(encoding="utf-8")
final_manifest = manifest_path.read_text(encoding="utf-8")
device_actions = (root / "android/app/src/main/java/com/credixcel/control/device/DeviceActions.kt").read_text(encoding="utf-8")
if "Intent.ACTION_USER_PRESENT" not in final_receiver or "Intent.ACTION_BOOT_COMPLETED" not in final_receiver:
    raise SystemExit("Receiver must accept USER_PRESENT and BOOT_COMPLETED")
if "android.intent.action.USER_PRESENT" not in final_manifest:
    raise SystemExit("Manifest does not register USER_PRESENT")
if "android.intent.action.USER_UNLOCKED" in final_manifest:
    raise SystemExit("Manifest must not register USER_UNLOCKED; Android documents it as registered-receiver-only")
if "authenticated_UNLOCK_DEVICE" not in device_actions:
    raise SystemExit("Authenticated unlock protection is missing")
if "BOOT_RECOVERY_DUPLICATE_SKIPPED" not in final_receiver:
    raise SystemExit("Per-boot duplicate guard was unexpectedly removed")

print("PASS: manifest receiver uses USER_PRESENT, which is not restricted to dynamic receivers")
print("PASS: BOOT_COMPLETED remains the fallback; per-boot duplicate protection is retained")
print("PASS: authenticated UNLOCK_DEVICE guard remains intact")
print("PASS: no change to Lock Task policy, protection state, API server, or FCM")
print("PASS: versionName=1.4.9-r13 versionCode=61")
