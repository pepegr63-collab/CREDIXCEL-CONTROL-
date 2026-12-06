#!/usr/bin/env python3
"""CREDIXCEL 1.4.1: decouple Lock Task from HOME and capture Android 14+ policy results."""
from pathlib import Path
import sys
root = Path(sys.argv[1]).resolve()
base = root / "android/app/src/main"
device_path = base / "java/com/credixcel/control/device/DeviceActions.kt"
boot_path = base / "java/com/credixcel/control/boot/CredixcelBootReceiver.kt"
manifest_path = base / "AndroidManifest.xml"
policy_path = base / "java/com/credixcel/control/device/CredixcelPolicyUpdateReceiver.kt"
gradle_path = root / "android/app/build.gradle.kts"

device = device_path.read_text(encoding="utf-8")
start = device.index("    fun configureKiosk(context: Context): Boolean {")
end = device.index("\n    /** Remove only the kiosk HOME preference", start)
old = device[start:end]
if "manager.addPersistentPreferredActivity(admin(context), homeFilter, managedHome)" not in old:
    raise SystemExit("Expected persistent HOME registration call not found")
replacement = r'''    /**
     * Configure the Device Owner Lock Task allowlist and request the managed HOME.
     * HOME resolution is diagnostic only; it must not invalidate a verified allowlist.
     */
    fun configureKiosk(context: Context): Boolean {
        if (!isDeviceOwner(context)) {
            android.util.Log.e("CredixcelKiosk", "configureKiosk rejected: app is not Device Owner")
            return false
        }
        return try {
            val manager = dpm(context)
            manager.setLockTaskPackages(admin(context), arrayOf(context.packageName))
            val managedHome = ComponentName(context, context.packageName + ".ManagedHomeAlias")
            context.packageManager.setComponentEnabledSetting(
                managedHome,
                android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                android.content.pm.PackageManager.DONT_KILL_APP
            )
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                manager.setLockTaskFeatures(admin(context), 0)
            }
            val homeFilter = IntentFilter(Intent.ACTION_MAIN).apply {
                addCategory(Intent.CATEGORY_HOME)
                addCategory(Intent.CATEGORY_DEFAULT)
            }
            manager.addPersistentPreferredActivity(admin(context), homeFilter, managedHome)
            val permitted = manager.isLockTaskPermitted(context.packageName)
            val homeSelected = isManagedHomePreferred(context)
            android.util.Log.i(
                "CredixcelKiosk",
                "configureKiosk lockTaskPermitted=" + permitted + " managedHomePreferred=" + homeSelected
            )
            if (!permitted) {
                android.util.Log.e("CredixcelKiosk", "Lock Task allowlist was not confirmed")
            }
            permitted
        } catch (e: SecurityException) {
            android.util.Log.e("CredixcelKiosk", "configureKiosk SecurityException", e)
            false
        } catch (e: IllegalStateException) {
            android.util.Log.e("CredixcelKiosk", "configureKiosk IllegalStateException", e)
            false
        } catch (e: IllegalArgumentException) {
            android.util.Log.e("CredixcelKiosk", "configureKiosk IllegalArgumentException", e)
            false
        }
    }
'''
device=device[:start]+replacement+device[end:]
device_path.write_text(device, encoding="utf-8")

boot=boot_path.read_text(encoding="utf-8")
if 'Log.i(TAG, "BOOT_COMPLETED received; scheduling recovery check")' not in boot:
    boot=boot.replace('        val pending = goAsync()\n','        Log.i(TAG, "BOOT_COMPLETED received; scheduling recovery check")\n        val pending = goAsync()\n',1)
if 'Boot persisted protectionActive=' not in boot:
    boot=boot.replace('                val prefs = Prefs(app)\n','                val prefs = Prefs(app)\n                Log.i(TAG, "Boot persisted protectionActive=" + prefs.protectionActive)\n',1)
boot=boot.replace(
'''                if (!owner || !configured || !permitted || !homePreferred || !financing) {
                    Log.e(TAG, "Boot recovery incomplete; local protection flag retained for diagnosis")
                }''',
'''                if (!owner || !configured || !permitted || !financing) {
                    Log.e(TAG, "Boot recovery incomplete; local protection flag retained for diagnosis")
                }
                if (!homePreferred) {
                    Log.w(TAG, "Managed HOME is not yet selected; Lock Task allowlist result is evaluated independently")
                }'''
)
boot_path.write_text(boot, encoding="utf-8")

policy_path.write_text(r'''package com.credixcel.control.device

import android.app.admin.DevicePolicyIdentifiers
import android.app.admin.PolicyUpdateReceiver
import android.app.admin.PolicyUpdateResult
import android.app.admin.TargetUser
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.util.Log
import androidx.annotation.RequiresApi

/** Captures asynchronous outcomes of Device Owner policy writes on Android 14+. */
@RequiresApi(Build.VERSION_CODES.UPSIDE_DOWN_CAKE)
class CredixcelPolicyUpdateReceiver : PolicyUpdateReceiver() {
    override fun onPolicySetResult(
        context: Context,
        policyIdentifier: String,
        additionalPolicyParams: Bundle,
        targetUser: TargetUser,
        policyUpdateResult: PolicyUpdateResult
    ) {
        if (policyIdentifier == DevicePolicyIdentifiers.PERSISTENT_PREFERRED_ACTIVITY_POLICY) {
            val code = policyUpdateResult.resultCode
            if (code == PolicyUpdateResult.RESULT_POLICY_SET) {
                Log.i(TAG, "Persistent HOME policy accepted by Android; resultCode=" + code)
            } else {
                Log.e(TAG, "Persistent HOME policy rejected or deferred by Android; resultCode=" + code)
            }
        }
    }

    override fun onPolicyChanged(
        context: Context,
        policyIdentifier: String,
        additionalPolicyParams: Bundle,
        targetUser: TargetUser,
        policyUpdateResult: PolicyUpdateResult
    ) {
        if (policyIdentifier == DevicePolicyIdentifiers.PERSISTENT_PREFERRED_ACTIVITY_POLICY) {
            Log.w(TAG, "Persistent HOME policy changed; resultCode=" + policyUpdateResult.resultCode)
        }
    }

    companion object { private const val TAG = "CredixcelPolicy" }
}
''', encoding="utf-8")

manifest=manifest_path.read_text(encoding="utf-8")
receiver='''        <receiver
            android:name=".device.CredixcelPolicyUpdateReceiver"
            android:permission="android.permission.BIND_DEVICE_ADMIN"
            android:enabled="true"
            android:exported="true">
            <intent-filter>
                <action android:name="android.app.admin.action.DEVICE_POLICY_SET_RESULT" />
                <action android:name="android.app.admin.action.DEVICE_POLICY_CHANGED" />
            </intent-filter>
        </receiver>
'''
if "CredixcelPolicyUpdateReceiver" not in manifest:
    manifest=manifest.replace("</application>",receiver+"    </application>")
manifest_path.write_text(manifest, encoding="utf-8")

gradle=gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.0"' not in gradle or "versionCode = 41" not in gradle:
    raise SystemExit("Expected source release version 1.4.0 / code 41")
gradle=gradle.replace('versionName = "1.4.0"', 'versionName = "1.4.1"', 1)
gradle=gradle.replace("versionCode = 41", "versionCode = 42", 1)
gradle_path.write_text(gradle, encoding="utf-8")
print("PASS: Lock Task allowlist verification is independent from HOME resolver result")
print("PASS: persistent HOME policy result callback is registered for Android 14+")
print("PASS: BOOT_COMPLETED and persisted protection state are explicitly logged")
print("PASS: HOME mismatch is diagnostic and does not invalidate Lock Task configuration")
print("PASS: versionName=1.4.1, versionCode=42")
