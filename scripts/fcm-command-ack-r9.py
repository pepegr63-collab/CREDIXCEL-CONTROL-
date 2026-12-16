#!/usr/bin/env python3
"""Harden FCM command execution and ACK reporting for CREDIXCEL r9."""
from pathlib import Path
import re
import sys

if len(sys.argv) != 2:
    raise SystemExit("usage: fcm-command-ack-r9.py PROJECT_DIR")

root = Path(sys.argv[1])
service_path = root / "android/app/src/main/java/com/credixcel/control/messaging/CredixcelMessagingService.kt"
gradle_path = root / "android/app/build.gradle.kts"
for path in (service_path, gradle_path):
    if not path.is_file():
        raise SystemExit(f"Missing required generated Android file: {path}")

service = service_path.read_text(encoding="utf-8")
start_marker = "    /** Claim and execute a command using the authenticated Render API. */"
end_marker = "    private fun registerToken(prefs: Prefs, fcmToken: String) {"
if service.count(end_marker) != 1:
    raise SystemExit("Expected exactly one generated registerToken anchor.")
has_processor = service.count("private fun processServerCommand(") == 1
if service.count("private fun processServerCommand(") > 1:
    raise SystemExit("Multiple generated FCM command processors found; refusing ambiguous patch.")
if has_processor and service.count(start_marker) != 1:
    raise SystemExit("Existing FCM processor has an unexpected documentation anchor.")
if not has_processor and service.count(start_marker) != 0:
    raise SystemExit("Unexpected FCM processor marker without its function declaration.")
start = service.index(start_marker) if has_processor else service.index(end_marker)
end = service.index(end_marker, start)
if has_processor and end <= start:
    raise SystemExit("FCM command processor boundaries are invalid.")

replacement = r'''    /** Claim, execute and always report a terminal result for a claimed command. */
    private fun processServerCommand(
        prefs: Prefs,
        pushedDeviceId: String,
        commandId: String,
        pushedAction: String
    ) {
        val deviceId = prefs.deviceId ?: run {
            android.util.Log.e("CREDIXCEL-FCM", "Cannot process command: local deviceId is missing; commandId=" + commandId)
            return
        }
        val deviceToken = prefs.token ?: run {
            android.util.Log.e("CREDIXCEL-FCM", "Cannot process command: device token is missing; commandId=" + commandId)
            return
        }
        if (pushedDeviceId != deviceId) {
            android.util.Log.e("CREDIXCEL-FCM", "Rejected command for a different device; commandId=" + commandId)
            return
        }

        CoroutineScope(Dispatchers.IO).launch {
            val serviceApi = api(prefs.serverUrl)
            val claimed = try {
                serviceApi.claimCommand(
                    com.credixcel.control.network.CommandClaimRequest(deviceId, deviceToken, commandId)
                )
            } catch (error: Exception) {
                android.util.Log.e("CREDIXCEL-FCM", "Command claim failed; commandId=" + commandId, error)
                return@launch
            }

            val execution = try {
                if (claimed.commandId != commandId || claimed.action != pushedAction) {
                    false to "COMMAND_PAYLOAD_MISMATCH"
                } else when (claimed.action) {
                    "LOCK_DEVICE" -> {
                        // Fail closed: retain the local protection flag before changing device policy.
                        prefs.protectionActive = true
                        val configured = DeviceActions.isDeviceOwner(this@CredixcelMessagingService) &&
                            DeviceActions.configureKiosk(this@CredixcelMessagingService) &&
                            DeviceActions.applyFinancingProtection(this@CredixcelMessagingService)
                        val locked = configured && DeviceActions.lock(this@CredixcelMessagingService)
                        if (locked) {
                            android.util.Log.i("CREDIXCEL-FCM", "LOCK_DEVICE executed; commandId=" + commandId)
                            true to "LOCKED_BY_FCM_COMMAND"
                        } else {
                            android.util.Log.e("CREDIXCEL-FCM", "LOCK_DEVICE returned false; commandId=" + commandId)
                            false to "LOCK_FAILED_PROTECTION_RETAINED"
                        }
                    }
                    "PING" -> {
                        android.util.Log.i("CREDIXCEL-FCM", "PING received and claimed; commandId=" + commandId)
                        true to "PING_RECEIVED"
                    }
                    else -> false to "UNSUPPORTED_COMMAND_ACTION:" + claimed.action
                }
            } catch (error: Exception) {
                android.util.Log.e("CREDIXCEL-FCM", "Command execution threw an exception; commandId=" + commandId, error)
                false to "COMMAND_EXECUTION_EXCEPTION:" + error.javaClass.simpleName
            }

            // ACK is attempted even when DeviceActions or command handling throws.
            var acknowledged = false
            repeat(3) { attempt ->
                if (!acknowledged) {
                    try {
                        val response = serviceApi.acknowledgeCommand(
                            com.credixcel.control.network.CommandAckRequest(
                                deviceId, deviceToken, commandId, execution.first, execution.second
                            )
                        )
                        if (response.acknowledged) {
                            acknowledged = true
                            android.util.Log.i(
                                "CREDIXCEL-FCM",
                                "Command ACK confirmed; commandId=" + commandId + " status=" + response.status
                            )
                        } else {
                            android.util.Log.e(
                                "CREDIXCEL-FCM",
                                "Server did not confirm command ACK; commandId=" + commandId +
                                    " attempt=" + (attempt + 1) + " status=" + response.status
                            )
                        }
                    } catch (error: Exception) {
                        android.util.Log.e(
                            "CREDIXCEL-FCM",
                            "Command ACK request failed; commandId=" + commandId +
                                " attempt=" + (attempt + 1),
                            error
                        )
                    }
                }
            }
            if (!acknowledged) {
                android.util.Log.e(
                    "CREDIXCEL-FCM",
                    "CRITICAL: command remains unconfirmed on server after three ACK attempts; commandId=" + commandId
                )
            }
        }
    }

'''
service = service[:start] + replacement + service[end:]

gradle = gradle_path.read_text(encoding="utf-8")
code_matches = list(re.finditer(r'(?m)^(\s*versionCode\s*=\s*)75\s*$', gradle))
name_matches = list(re.finditer(r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r8-six-digit"\s*$', gradle))
if len(code_matches) != 1 or len(name_matches) != 1:
    raise SystemExit(
        f"Unexpected base version; versionCode matches={len(code_matches)}, versionName matches={len(name_matches)}"
    )
gradle = re.sub(r'(?m)^(\s*versionCode\s*=\s*)75\s*$', r'\g<1>76', gradle, count=1)
gradle = re.sub(
    r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r8-six-digit"\s*$',
    r'\g<1>"1.4.11-offline-unlock-r9-fcm-ack"',
    gradle,
    count=1
)

required = [
    "Command execution threw an exception",
    "Command ACK request failed",
    "after three ACK attempts",
    "LOCKED_BY_FCM_COMMAND",
    "PING_RECEIVED",
]
for marker in required:
    if marker not in service:
        raise SystemExit("Missing required FCM diagnostic marker: " + marker)
if "runCatching {" in service[start:start + len(replacement)]:
    raise SystemExit("Old silent runCatching command wrapper remains.")

service_path.write_text(service, encoding="utf-8")
gradle_path.write_text(gradle, encoding="utf-8")
print("PASS: FCM claim failures are logged with command ID.")
print("PASS: LOCK_DEVICE and PING execution exceptions are converted into explicit failure ACKs.")
print("PASS: ACK is attempted up to three times and every unconfirmed ACK is logged.")
print("PASS: local protection flag is retained before LOCK_DEVICE policy operations.")
print("PASS: versionCode=76 versionName=1.4.11-offline-unlock-r9-fcm-ack")
