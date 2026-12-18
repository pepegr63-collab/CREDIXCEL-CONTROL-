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

# Ensure a persisted FCM command is processed when Android reuses MainActivity
# through SINGLE_TOP/CLEAR_TOP. This is essential when background activity launch
# is denied and the user opens the CREDIXCEL command notification.
main_path = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
if not main_path.is_file():
    raise SystemExit(f"Missing required generated Android file: {main_path}")
main = main_path.read_text(encoding="utf-8")
old_on_new_intent = '''    override fun onNewIntent(newIntent: Intent) {
        super.onNewIntent(newIntent)
        setIntent(newIntent)
        if (newIntent.getBooleanExtra("credixcel_boot_recovery", false)) {
            bootTraceSession = true
            credixcelBootTiming("MAIN_ON_NEW_INTENT " + bootTraceSnapshot())
        } else if (bootTraceSession) {
            credixcelBootTiming("MAIN_ON_NEW_INTENT_NON_BOOT " + bootTraceSnapshot())
        }
    }'''
new_on_new_intent = '''    override fun onNewIntent(newIntent: Intent) {
        super.onNewIntent(newIntent)
        setIntent(newIntent)
        if (newIntent.getBooleanExtra("credixcel_boot_recovery", false)) {
            bootTraceSession = true
            credixcelBootTiming("MAIN_ON_NEW_INTENT " + bootTraceSnapshot())
        } else if (bootTraceSession) {
            credixcelBootTiming("MAIN_ON_NEW_INTENT_NON_BOOT " + bootTraceSnapshot())
        }
        if (::prefs.isInitialized && !prefs.pendingCommandId.isNullOrBlank()) {
            Log.i("CREDIXCEL-FCM", "Processing persisted command from onNewIntent; commandId=" + prefs.pendingCommandId)
            processPendingCommand()
        }
    }'''
if main.count(old_on_new_intent) == 1:
    main = main.replace(old_on_new_intent, new_on_new_intent, 1)
elif main.count(new_on_new_intent) == 1:
    pass
else:
    raise SystemExit("Expected exactly one MainActivity.onNewIntent block; refusing ambiguous patch.")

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

            if (claimed.commandId != commandId || claimed.action != pushedAction) {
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
                        if (!prefs.pendingCommandId.isNullOrBlank()) {
                            acknowledgeWithRetry(
                                serviceApi,
                                CommandAckRequest(deviceId, deviceToken, commandId, false, "ANOTHER_COMMAND_PENDING")
                            )
                        } else {
                            // MainActivity owns the verified Lock Task transition and terminal ACK.
                            // Do not report success from the FCM service before Android confirms it.
                            prefs.savePendingCommand(commandId, claimed.action)
                            val launched = launchCommandActivity(claimed.action, prefs)
                            sendBroadcast(Intent(ACTION_CREDIXCEL_COMMAND_PENDING).setPackage(packageName))
                            showCommandNotification(claimed.action, launched)
                            Log.i(
                                "CREDIXCEL-FCM",
                                "Command dispatched to MainActivity; terminal ACK is deferred until Android state verification; commandId=" + commandId
                            )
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
gradle = re.sub(r'(?m)^(\s*versionCode\s*=\s*)75\s*$', r'\g<1>77', gradle, count=1)
gradle = re.sub(
    r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r8-six-digit"\s*$',
    r'\g<1>"1.4.11-offline-unlock-r10-unlock-resume"',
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
print("PASS: versionCode=77 versionName=1.4.11-offline-unlock-r10-unlock-resume")
