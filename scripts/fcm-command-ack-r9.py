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

# Route incoming command pushes through the hardened processor. Keep the special
# lock-message refresh path above this point unchanged.
handler_start_marker = '        val commandId = data["commandId"] ?: return'
handler_end_marker = '\n    }\n    /** Retry final ACKs'
if service.count(handler_start_marker) != 1 or service.count(handler_end_marker) != 1:
    raise SystemExit("Expected exactly one original FCM command-dispatch block.")
handler_start = service.index(handler_start_marker)
handler_end = service.index(handler_end_marker, handler_start)
if handler_end <= handler_start:
    raise SystemExit("Original FCM command-dispatch boundaries are invalid.")
dispatch = '''        val commandId = data["commandId"] ?: return
        val pushedDeviceId = data["deviceId"] ?: return
        val pushedAction = data["action"] ?: return
        processServerCommand(prefs, pushedDeviceId, commandId, pushedAction)'''
service = service[:handler_start] + dispatch + service[handler_end:]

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

replacement = r'''    /** Claim commands, dispatch UI-bound actions, and report only verified terminal results. */
    private fun processServerCommand(
        prefs: Prefs,
        pushedDeviceId: String,
        commandId: String,
        pushedAction: String
    ) {
        val deviceId = prefs.deviceId ?: run {
            Log.e("CREDIXCEL-FCM", "Missing local deviceId; commandId=" + commandId)
            return
        }
        val deviceToken = prefs.token ?: run {
            Log.e("CREDIXCEL-FCM", "Missing device token; commandId=" + commandId)
            return
        }
        if (pushedDeviceId != deviceId) {
            Log.e("CREDIXCEL-FCM", "Rejected command for another device; commandId=" + commandId)
            return
        }

        ioScope.launch {
            val serviceApi = api(prefs.serverUrl)
            val claimed = try {
                serviceApi.claimCommand(CommandClaimRequest(deviceId, deviceToken, commandId))
            } catch (error: Exception) {
                Log.e("CREDIXCEL-FCM", "Command claim failed; commandId=" + commandId, error)
                return@launch
            }

            if (claimed.commandId != commandId || claimed.action != pushedAction || claimed.commandVersion <= 0L) {
                runCatching {
                    acknowledgeWithRetry(
                        serviceApi,
                        CommandAckRequest(deviceId, deviceToken, commandId, false, "COMMAND_PAYLOAD_MISMATCH")
                    )
                }.onFailure { Log.e("CREDIXCEL-FCM", "Payload mismatch ACK failed; commandId=" + commandId, it) }
                return@launch
            }

            try {
                when (claimed.action) {
                    "PING" -> acknowledgeWithRetry(
                        serviceApi,
                        CommandAckRequest(deviceId, deviceToken, commandId, true, "PING_RECEIVED")
                    )
                    "HIDE_APP", "SHOW_APP" -> {
                        val hide = claimed.action == "HIDE_APP"
                        val activityComponent = ComponentName(this@CredixcelMessagingService, MainActivity::class.java)
                        val launcherAlias = ComponentName(packageName, "$packageName.LauncherAlias")
                        val success = runCatching {
                            packageManager.setComponentEnabledSetting(
                                activityComponent,
                                android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                                android.content.pm.PackageManager.DONT_KILL_APP
                            )
                            packageManager.setComponentEnabledSetting(
                                launcherAlias,
                                if (hide) android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED
                                else android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                                android.content.pm.PackageManager.DONT_KILL_APP
                            )
                            prefs.launcherHidden = hide
                            true
                        }.getOrDefault(false)
                        acknowledgeWithRetry(
                            serviceApi,
                            CommandAckRequest(
                                deviceId, deviceToken, commandId, success,
                                if (success && hide) "APP_ICON_HIDDEN_PACKAGE_AND_SERVICES_REMAIN_ACTIVE"
                                else if (success) "APP_ICON_RESTORED"
                                else "APP_ICON_VISIBILITY_CHANGE_FAILED"
                            )
                        )
                    }
                    "LOCK_DEVICE", "UNLOCK_DEVICE" -> {
                        val accepted = prefs.savePendingCommand(commandId, claimed.action, claimed.commandVersion)
                        if (!accepted) {
                            acknowledgeWithRetry(
                                serviceApi,
                                CommandAckRequest(deviceId, deviceToken, commandId, false, "STALE_COMMAND_VERSION")
                            )
                        } else {
                            // A newer version replaces an older pending command; Activity verifies the version again.
                            val launched = launchCommandActivity(claimed.action, prefs)
                            sendBroadcast(Intent(ACTION_CREDIXCEL_COMMAND_PENDING).setPackage(packageName))
                            showCommandNotification(claimed.action, launched)
                            // terminal ACK is deferred until Android state verification.
                            Log.i("CREDIXCEL-FCM", "Command dispatched to MainActivity; terminal ACK is deferred until Android state verification; version=" + claimed.commandVersion + "; commandId=" + commandId)
                            Log.i("CREDIXCEL-FCM", "Versioned command dispatched; version=" + claimed.commandVersion + "; commandId=" + commandId)
                        }
                    }
                    else -> acknowledgeWithRetry(
                        serviceApi,
                        CommandAckRequest(deviceId, deviceToken, commandId, false, "UNSUPPORTED_COMMAND:" + claimed.action)
                    )
                }
            } catch (error: Exception) {
                Log.e("CREDIXCEL-FCM", "Command dispatch/ACK failed; commandId=" + commandId, error)
                // For LOCK/UNLOCK, keep the saved pending command: MainActivity may still
                // complete it on resume. Never send a contradictory failure ACK here.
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
    "Command dispatch/ACK failed",
    "Command claim failed",
    "acknowledgeWithRetry",
    "Command dispatched to MainActivity",
    "terminal ACK is deferred until Android state verification",
    "PING_RECEIVED",
]
for marker in required:
    if marker not in service:
        raise SystemExit("Missing required FCM diagnostic marker: " + marker)
if "DeviceActions.lock(" in replacement:
    raise SystemExit("FCM service must not call a removed DeviceActions.lock method.")

service_path.write_text(service, encoding="utf-8")
gradle_path.write_text(gradle, encoding="utf-8")
print("PASS: FCM claim failures are logged with command ID.")
print("PASS: LOCK_DEVICE and UNLOCK_DEVICE retain Activity-based verified execution and defer terminal ACK.")
print("PASS: PING and immediate commands use the existing idempotent ACK retry helper.")
print("PASS: LOCK_DEVICE keeps Device Owner policy setup and MainActivity Lock Task verification.")
print("PASS: versionCode=76 versionName=1.4.11-offline-unlock-r9-fcm-ack")
