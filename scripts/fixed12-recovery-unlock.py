#!/usr/bin/env python3
"""Static safety gate for CREDIXCEL authenticated recovery UNLOCK, release 1.4.0."""
from pathlib import Path
import sys

root = Path(sys.argv[1])
base = root / "android/app/src/main"
api = (base / "java/com/credixcel/control/network/Api.kt").read_text()
service = (base / "java/com/credixcel/control/messaging/CredixcelMessagingService.kt").read_text()
activity = (base / "java/com/credixcel/control/MainActivity.kt").read_text()
device = (base / "java/com/credixcel/control/device/DeviceActions.kt").read_text()
gradle_lines = [line.strip() for line in (root / "android/app/build.gradle.kts").read_text().splitlines()]
release_start = activity.index("private suspend fun releaseKiosk()")
release_end = activity.index("\n    @Composable", release_start)
release_body = activity[release_start:release_end]

boot = (base / "java/com/credixcel/control/boot/CredixcelBootReceiver.kt").read_text()
manifest = (base / "AndroidManifest.xml").read_text()
policy_receiver = (base / "java/com/credixcel/control/device/CredixcelPolicyUpdateReceiver.kt").read_text()
configure_start = device.index("fun configureKiosk(context: Context): Boolean {")
configure_end = device.index("\n    /** Remove only the kiosk HOME preference", configure_start)
configure_body = device[configure_start:configure_end]
configure_start = device.index("fun configureKiosk(context: Context): Boolean {")
configure_end = device.index("\n    /** Remove only the kiosk HOME preference", configure_start)
configure_body = device[configure_start:configure_end]
checks = {
    "managed HOME queried": "resolveActivity(" in device and "return actual == expected" in device,
    "HOME diagnostics": "HOME resolved=$actual expected=$expected" in device,
    "Lock Task allowlist independent of HOME resolver": (
        "manager.addPersistentPreferredActivity(admin(context), homeFilter, managedHome)" in configure_body
        and "val homeSelected = isManagedHomePreferred(context)" in configure_body
        and "permitted" in configure_body
        and "permitted && homeSelected" not in configure_body
    ),
    "Android 14+ persistent HOME policy callback": (
        "class CredixcelPolicyUpdateReceiver : PolicyUpdateReceiver()" in policy_receiver
        and "DevicePolicyIdentifiers.PERSISTENT_PREFERRED_ACTIVITY_POLICY" in policy_receiver
        and "android.app.admin.action.DEVICE_POLICY_SET_RESULT" in manifest
        and "android.permission.BIND_DEVICE_ADMIN" in manifest
    ),
    "boot event and persisted protection logged": (
        "BOOT_COMPLETED received; scheduling recovery check" in boot
        and "Boot persisted protectionActive=" in boot
    ),
    "Lock Task allowlist is independent from HOME resolver": (
        "manager.addPersistentPreferredActivity(admin(context), homeFilter, managedHome)" in configure_body
        and "val homeSelected = isManagedHomePreferred(context)" in configure_body
        and "\n            permitted\n" in configure_body
        and "permitted && homeSelected" not in configure_body
    ),
    "boot event and persisted protection are logged": (
        "BOOT_COMPLETED received; scheduling recovery check" in boot
        and "Boot persisted protectionActive=" in boot
    ),
    "configureKiosk exceptions logged": "configureKiosk SecurityException" in device,
    "boot work asynchronous on IO": "Dispatchers.IO" in boot and "goAsync()" in boot,
    "boot HOME result logged": "managedHomePreferred=$homePreferred" in boot,
    "async receiver always finished": "pending.finish()" in boot,
    "authenticated command claim endpoint": '/api/device/commands/claim' in api,
    "authenticated command ACK endpoint": '/api/device/commands/ack' in api,
    "FCM stores the pending authenticated command": 'savePendingCommand(commandId, claimed.action)' in service,
    "FCM keeps notification fallback": 'showCommandNotification(claimed.action, launched)' in service,
    "pending UNLOCK is executed by foreground Activity": '"UNLOCK_DEVICE" ->' in activity and 'releaseKiosk()' in activity,
    "Lock Task exit is verified": "lockTaskModeState" in activity and "ActivityManager.LOCK_TASK_MODE_NONE" in activity,
    "kiosk configuration is removed in release path": 'DeviceActions.clearKioskConfiguration(this)' in release_body,
    "financing policies are released in release path": 'DeviceActions.releaseFinancingProtection(this)' in release_body,
    "release clears HOME and allowlist before stopping Lock Task": (
        release_body.find("DeviceActions.clearKioskConfiguration(this)") >= 0
        and release_body.find("DeviceActions.clearKioskConfiguration(this)") < release_body.find("stopLockTask()")
    ),
    "release waits for Android to exit all Lock Task tasks": (
        "for (attempt in 0 until 40)" in release_body
        and "ActivityManager.LOCK_TASK_MODE_NONE" in release_body
    ),
    "financing restrictions are removed only after Lock Task exit": (
        release_body.find("ActivityManager.LOCK_TASK_MODE_NONE") < release_body.find("DeviceActions.releaseFinancingProtection(this)")
    ),
    "failed release preserves protection flag": "prefs.protectionActive = true" in release_body and "UNLOCK_FAILED" in release_body,
    "allowlist removal is verified against DevicePolicyManager": "!manager.isLockTaskPermitted(context.packageName)" in device,
    "ACK occurs after execution result": 'acknowledgeCommand(CommandAckRequest(id, deviceToken, commandId, success, result))' in activity,
    "strict Lock Task flags disable optional system UI": "manager.setLockTaskFeatures(admin(context), 0)" in device,
    "notification shade is disabled in Lock Task": "LOCK_TASK_FEATURE_NOTIFICATIONS" not in device,
    "UNLOCK returns HOME only after successful ACK": (
        'if (acknowledged)' in activity
        and 'if (action == "UNLOCK_DEVICE" && success)' in activity
        and activity.find("if (acknowledged)") < activity.find("returnToSystemHome()")
    ),
    "HOME selection excludes CREDIXCEL and ResolverActivity": (
        "queryIntentActivities" in activity
        and "info.packageName != packageName" in activity
        and '!info.name.endsWith(".ResolverActivity")' in activity
    ),
    "HOME return explicitly launches selected system launcher": (
        "component = android.content.ComponentName(launcher.packageName, launcher.name)" in activity
        and "startActivity(explicitHome)" in activity
        and "finish()" in activity
    ),
    "release versionCode 42": "versionCode = 42" in gradle_lines,
    "release versionName 1.4.1": 'versionName = "1.4.1"' in gradle_lines,
}
failed = [name for name, ok in checks.items() if not ok]
for name, ok in checks.items():
    print(("PASS" if ok else "FAIL") + ": " + name)
if failed:
    raise SystemExit("Recovery UNLOCK static validation failed: " + ", ".join(failed))
print("Authenticated recovery UNLOCK static validation passed.")
