#!/usr/bin/env python3
"""Use already-verified Device Owner policies for a faster local-first boot lock (r17)."""
from pathlib import Path
import re
import sys

root = Path(sys.argv[1]).resolve()
base = root / "android/app/src/main/java/com/credixcel/control"
main_path = base / "MainActivity.kt"
actions_path = base / "device/DeviceActions.kt"
gradle_path = root / "android/app/build.gradle.kts"

for path in (main_path, actions_path, gradle_path):
    if not path.is_file():
        raise SystemExit(f"Missing expected source file: {path}")

actions = actions_path.read_text(encoding="utf-8")
marker = "    fun isLockTaskPermitted(context: Context): Boolean =\n        dpm(context).isLockTaskPermitted(context.packageName)\n"
helper = marker + """
    /** True only when the managed HOME alias is already enabled by the authorized kiosk setup. */
    fun isManagedHomeAliasEnabled(context: Context): Boolean {
        val alias = ComponentName(context, context.packageName + ".ManagedHomeAlias")
        return context.packageManager.getComponentEnabledSetting(alias) ==
            android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED
    }

    /** Read-only verification of the three financing restrictions already applied by this DPC. */
    fun isFinancingProtectionApplied(context: Context): Boolean {
        if (!isDeviceOwner(context)) return false
        return runCatching {
            val manager = dpm(context)
            val userManager = context.getSystemService(android.os.UserManager::class.java)
            manager.isUninstallBlocked(admin(context), context.packageName) &&
                userManager.hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET) &&
                userManager.hasUserRestriction(UserManager.DISALLOW_SAFE_BOOT)
        }.getOrDefault(false)
    }
"""
if "fun isManagedHomeAliasEnabled" not in actions:
    if marker not in actions:
        raise SystemExit("Could not locate the exact DeviceActions Lock Task permission helper")
    actions = actions.replace(marker, helper, 1)
actions_path.write_text(actions, encoding="utf-8")

main = main_path.read_text(encoding="utf-8")

# A runtime notification permission prompt must not interrupt a protected boot recovery.
old_permission = """        if (android.os.Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 1207)
        }"""
new_permission = """        // Do not show a runtime permission dialog during protected boot recovery.
        // Notification permission can be requested during an ordinary, unprotected app session.
        if (!bootTraceSession && !prefs.protectionActive &&
            android.os.Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 1207)
        }"""
if old_permission in main:
    main = main.replace(old_permission, new_permission, 1)
elif "Do not show a runtime permission dialog during protected boot recovery." not in main:
    raise SystemExit("Could not locate the exact notification permission prompt")

old_entry = """                val owner = DeviceActions.isDeviceOwner(this@MainActivity)
                val configured = owner && DeviceActions.configureKiosk(this@MainActivity)
                val permitted = owner && DeviceActions.isLockTaskPermitted(this@MainActivity)
                val financing = owner && configured && permitted &&
                    DeviceActions.applyFinancingProtection(this@MainActivity)
                BootTrace.record(this@MainActivity, "LOCK_ENTRY_POLICY owner=$owner configured=$configured " +
                    "permitted=$permitted financing=$financing")"""
new_entry = """                val owner = DeviceActions.isDeviceOwner(this@MainActivity)
                val permittedBefore = owner && DeviceActions.isLockTaskPermitted(this@MainActivity)
                val aliasEnabledBefore = owner && DeviceActions.isManagedHomeAliasEnabled(this@MainActivity)
                val homePreferredBefore = owner && DeviceActions.isManagedHomePreferred(this@MainActivity)
                val financingAlreadyApplied = owner &&
                    DeviceActions.isFinancingProtectionApplied(this@MainActivity)

                // DPM policies persist across reboot. If every required policy is already
                // verified, avoid rewriting them on the critical boot path and start Lock Task.
                val verifiedFastPath = owner && permittedBefore && aliasEnabledBefore &&
                    homePreferredBefore && financingAlreadyApplied
                BootTrace.record(this@MainActivity, "LOCK_ENTRY_FAST_PATH verified=$verifiedFastPath " +
                    "owner=$owner permittedBefore=$permittedBefore aliasEnabled=$aliasEnabledBefore " +
                    "homePreferred=$homePreferredBefore financingAlreadyApplied=$financingAlreadyApplied")

                val configured = if (verifiedFastPath) true
                    else owner && DeviceActions.configureKiosk(this@MainActivity)
                val permitted = owner && DeviceActions.isLockTaskPermitted(this@MainActivity)
                val financing = if (verifiedFastPath) true
                    else owner && configured && permitted &&
                        DeviceActions.applyFinancingProtection(this@MainActivity)
                BootTrace.record(this@MainActivity, "LOCK_ENTRY_POLICY owner=$owner configured=$configured " +
                    "permitted=$permitted financing=$financing fastPath=$verifiedFastPath")"""
if old_entry in main:
    main = main.replace(old_entry, new_entry, 1)
elif "LOCK_ENTRY_FAST_PATH verified=$verifiedFastPath" not in main:
    raise SystemExit("Could not locate the exact r16 lock-entry policy block")

main_path.write_text(main, encoding="utf-8")

gradle = gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r16"' in gradle and re.search(r"(?m)^\s*versionCode\s*=\s*64\s*$", gradle):
    gradle = gradle.replace("versionCode = 64", "versionCode = 65", 1)
    gradle = gradle.replace('versionName = "1.4.9-r16"', 'versionName = "1.4.9-r17"', 1)
elif not ('versionName = "1.4.9-r17"' in gradle and re.search(r"(?m)^\s*versionCode\s*=\s*65\s*$", gradle)):
    raise SystemExit("The source must be exactly r16 / versionCode 64")
gradle_path.write_text(gradle, encoding="utf-8")

# Fail closed: fast path is read-only and requires every persisted policy to be confirmed.
assert "isManagedHomeAliasEnabled" in actions
assert "isFinancingProtectionApplied" in actions
assert "verifiedFastPath = owner && permittedBefore && aliasEnabledBefore" in main
assert "homePreferredBefore && financingAlreadyApplied" in main
assert "if (verifiedFastPath) true" in main
assert "DeviceActions.applyFinancingProtection(this@MainActivity)" in main
assert "authenticated_UNLOCK_DEVICE" in main or "UNLOCK_DEVICE remains required" in main
assert "Do not show a runtime permission dialog during protected boot recovery." in main
assert "versionCode = 65" in gradle and 'versionName = "1.4.9-r17"' in gradle

print("PASS: r17 fast path requires Device Owner, Lock Task allowlist, HOME alias, HOME preference and all financing restrictions")
print("PASS: already-verified persistent DPM policies are not rewritten on the critical boot path")
print("PASS: missing policy falls back to the original configure-and-verify recovery path")
print("PASS: protected boot recovery does not display a notification permission dialog")
print("PASS: no change to authenticated UNLOCK_DEVICE, FCM command protocol, server, or enrollment")
print("PASS: versionName=1.4.9-r17 versionCode=65")
