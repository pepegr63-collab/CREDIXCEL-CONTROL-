#!/usr/bin/env python3
"""Validate FCM command routing without false positives from Kotlin comments."""
from pathlib import Path
import re
import sys

if len(sys.argv) != 2:
    raise SystemExit("usage: validate-fcm-command-ack-r9.py PROJECT_DIR")

root = Path(sys.argv[1])
service = root / "android/app/src/main/java/com/credixcel/control/messaging/CredixcelMessagingService.kt"
main = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
gradle = root / "android/app/build.gradle.kts"
for path in (service, main, gradle):
    if not path.is_file():
        raise SystemExit(f"Missing generated Android file: {path}")

src = service.read_text(encoding="utf-8")
activity = main.read_text(encoding="utf-8")
version = gradle.read_text(encoding="utf-8")

required = {
    "FCM claim failure diagnostic": "Command claim failed" in src,
    "FCM routes through persisted command processor":
        'processServerCommand(prefs, pushedDeviceId, commandId, pushedAction)' in src,
    "activity receives command via notification path":
        "Command dispatched to MainActivity" in src,
    "terminal ACK waits for Android state verification":
        "terminal ACK is deferred until Android state verification" in src,
    "MainActivity resumes persisted commands":
        "pendingCommandId" in activity and "processPendingCommand()" in activity,
    "versionCode 77": re.search(r"(?m)^\\s*versionCode\\s*=\\s*77\\s*$", version) is not None,
    "expected versionName":
        'versionName = "1.4.11-offline-unlock-r10-unlock-resume"' in version,
}
failed = [name for name, ok in required.items() if not ok]
if failed:
    raise SystemExit("FCM validation failed: " + "; ".join(failed))

# Strip Kotlin line/block comments before checking executable calls. This avoids
# rejecting explanatory comments while still forbidding direct lock execution
# from FirebaseMessagingService; MainActivity must verify the Lock Task state.
code = re.sub(r"/\\*.*?\\*/", "", src, flags=re.S)
code = re.sub(r"(?m)//.*$", "", code)
if re.search(r"\\bDeviceActions\\s*\\.\\s*lock\\s*\\(", code):
    raise SystemExit("FCM service directly invokes DeviceActions.lock(); use the verified Activity command path.")

print("PASS: FCM claim/ACK diagnostics and Activity-based verified command routing.")
print("PASS: no direct DeviceActions.lock invocation in FirebaseMessagingService.")
print("PASS: versionCode=77 versionName=1.4.11-offline-unlock-r10-unlock-resume")
