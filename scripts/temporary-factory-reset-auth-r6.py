#!/usr/bin/env python3
"""Wire signed, device-bound, one-shot 30-minute factory-reset authorization into the r11 APK."""
from pathlib import Path
import re
import sys

if len(sys.argv) != 2:
    raise SystemExit("usage: temporary-factory-reset-auth-r6.py PROJECT_DIR")

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"
api_path = base / "network/Api.kt"
service_path = base / "messaging/CredixcelMessagingService.kt"
device_path = base / "device/DeviceActions.kt"
main_path = base / "MainActivity.kt"
boot_path = base / "boot/CredixcelBootReceiver.kt"
gradle_path = root / "android/app/build.gradle.kts"
for path in (api_path, service_path, device_path, main_path, boot_path, gradle_path):
    if not path.is_file():
        raise SystemExit("Missing required Android source: " + str(path))

# The authenticated claim endpoint returns the signed authorization alongside commandVersion.
api = api_path.read_text(encoding="utf-8")
model = """data class CommandClaimResponse(
    val commandId: String,
    val action: String,
    val commandVersion: Long
)"""
updated_model = """data class CommandClaimResponse(
    val commandId: String,
    val action: String,
    val commandVersion: Long,
    val authorization: String? = null
)"""
if model in api:
    api = api.replace(model, updated_model, 1)
elif updated_model not in api:
    raise SystemExit("Could not safely extend CommandClaimResponse with the signed authorization.")

service = service_path.read_text(encoding="utf-8")
anchor = '''                    "LOCK_DEVICE", "UNLOCK_DEVICE" -> {'''
if service.count(anchor) != 1:
    raise SystemExit("Expected exactly one versioned LOCK/UNLOCK dispatch anchor.")
case = '''                    "AUTHORIZE_FACTORY_RESET" -> {
                        val authorization = claimed.authorization.orEmpty()
                        val (success, result) = com.credixcel.control.device.FactoryResetAuthorization
                            .applyTemporary(this@CredixcelMessagingService, authorization, deviceId, commandId)
                        acknowledgeWithRetry(
                            serviceApi,
                            CommandAckRequest(deviceId, deviceToken, commandId, success, result)
                        )
                    }
'''
if '"AUTHORIZE_FACTORY_RESET" -> {' not in service:
    service = service.replace(anchor, case + anchor, 1)

# The expiry worker and lifecycle checks share one persisted authorization record.
helper_path = base / "device/FactoryResetAuthorization.kt"
helper = r'''package com.credixcel.control.device

import android.content.Context
import android.provider.Settings
import android.util.Base64
import android.util.Log
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONObject
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.concurrent.TimeUnit

object FactoryResetAuthorization {
    private const val TAG = "CREDIXCEL_RESET_AUTH"
    private const val PREFS = "credixcel_factory_reset_temporary_auth"
    private const val KEY_EXPIRES = "expires_at"
    private const val KEY_JTIS = "consumed_jtis"
    private const val WORK_NAME = "credixcel_factory_reset_authorization_expiry"
    private const val MAX_WINDOW_MS = 30L * 60L * 1000L
    private const val PUBLIC_KEY_DER_BASE64 = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqnhb+UPJnKUk41fwAo9X0u0gf9Pw4yXvd9gT8UZyuwPXvR4T8v6kFA64QqIi6DBxiAZ0yTr8lN/03C/KvZx5rUL7h7bUDZrOqo9wEp6hPk967bXpbb+/Lbs7wWuI/Na8/wHkUCwgZ+eoXX3z5FiKZ4UPIIZWtfi0lDgfawflqXTpxMv6qAKpw5XI2Kk4BK0KWZMyeK6/Voj3SuoVXn0NR3pEhjvCsolkrB3TpP7eCMV9nR9TR1/+cajaunB+OlUsJg3aQ8glQkQ27TeKTcUfSWP04tsm/bTsUQTa+dRcMQkHUaTr4UDGQUxSCM5PNmyFTM0jMCheZDU/80moXlJrcwIDAQAB"

    fun applyTemporary(context: Context, token: String, expectedDeviceId: String, expectedCommandId: String): Pair<Boolean, String> {
        return try {
            val parts = token.split('.')
            if (parts.size != 2 || parts.any { it.isBlank() }) return false to "RESET_AUTH_TOKEN_INVALID"
            val payloadBytes = Base64.decode(parts[0], Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING)
            val signatureBytes = Base64.decode(parts[1], Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING)
            val publicBytes = Base64.decode(PUBLIC_KEY_DER_BASE64, Base64.DEFAULT)
            val publicKey = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(publicBytes))
            val verifier = Signature.getInstance("SHA256withRSA")
            verifier.initVerify(publicKey)
            verifier.update(parts[0].toByteArray(Charsets.US_ASCII))
            if (!verifier.verify(signatureBytes)) return false to "RESET_AUTH_SIGNATURE_INVALID"

            val payload = JSONObject(String(payloadBytes, Charsets.UTF_8))
            val now = System.currentTimeMillis()
            val issuedAt = payload.optLong("issuedAt", 0L)
            val expiresAt = payload.optLong("expiresAt", 0L)
            val androidId = Settings.Secure.getString(context.contentResolver, Settings.Secure.ANDROID_ID).orEmpty()
            if (payload.optInt("v") != 1 ||
                payload.optString("iss") != "CREDIXCEL-Control" ||
                payload.optString("aud") != "CREDIXCEL-Android" ||
                payload.optString("purpose") != "FACTORY_RESET_AUTHORIZATION" ||
                payload.optString("deviceId") != expectedDeviceId ||
                payload.optString("commandId") != expectedCommandId ||
                payload.optString("androidId") != androidId ||
                androidId.isBlank() ||
                issuedAt <= 0L || issuedAt > now + 60_000L ||
                expiresAt <= now || expiresAt <= issuedAt ||
                expiresAt - issuedAt > MAX_WINDOW_MS || expiresAt - now > MAX_WINDOW_MS
            ) return false to "RESET_AUTH_BINDING_OR_EXPIRY_INVALID"

            val jti = payload.optString("jti")
            if (jti.isBlank()) return false to "RESET_AUTH_JTI_MISSING"
            val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            val consumed = prefs.getStringSet(KEY_JTIS, emptySet()).orEmpty().toMutableSet()
            if (consumed.contains(jti)) return false to "RESET_AUTH_REPLAY_REJECTED"
            if (!DeviceActions.isDeviceOwner(context)) return false to "DEVICE_OWNER_NOT_CONFIRMED"
            if (!DeviceActions.applyFactoryResetPolicy(context, false)) return false to "ANDROID_DID_NOT_CONFIRM_RESET_PERMISSION"

            consumed.add(jti)
            while (consumed.size > 128) consumed.remove(consumed.first())
            val persisted = prefs.edit()
                .putLong(KEY_EXPIRES, expiresAt)
                .putStringSet(KEY_JTIS, consumed)
                .putString("last_command_id", expectedCommandId)
                .commit()
            if (!persisted) {
                DeviceActions.ensureFactoryResetBlocked(context, "RESET_AUTH_PERSISTENCE_FAILED")
                return false to "RESET_AUTH_PERSISTENCE_FAILED"
            }
            scheduleExpiry(context, expiresAt)
            Log.i(TAG, "temporary factory-reset permission enabled until=$expiresAt commandId=$expectedCommandId")
            true to "FACTORY_RESET_PERMISSION_ENABLED_UNTIL_$expiresAt"
        } catch (error: Exception) {
            Log.e(TAG, "signed temporary authorization failed", error)
            false to "RESET_AUTH_VALIDATION_ERROR"
        }
    }

    fun enforceOnResume(context: Context, reason: String): Boolean {
        val expiresAt = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getLong(KEY_EXPIRES, 0L)
        if (expiresAt > System.currentTimeMillis()) return true
        if (expiresAt > 0L) return expireIfDue(context, reason)
        return DeviceActions.ensureFactoryResetBlocked(context, reason)
    }

    fun revokeOnBoot(context: Context, reason: String): Boolean {
        runCatching { context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().remove(KEY_EXPIRES).remove("last_command_id").commit() }
        WorkManager.getInstance(context).cancelUniqueWork(WORK_NAME)
        return DeviceActions.ensureFactoryResetBlocked(context, reason)
    }

    internal fun expireIfDue(context: Context, reason: String): Boolean {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val expiresAt = prefs.getLong(KEY_EXPIRES, 0L)
        if (expiresAt <= 0L) return DeviceActions.ensureFactoryResetBlocked(context, reason)
        val remaining = expiresAt - System.currentTimeMillis()
        if (remaining > 0L) {
            scheduleExpiry(context, expiresAt)
            return false
        }
        val blocked = DeviceActions.ensureFactoryResetBlocked(context, reason)
        if (blocked) {
            prefs.edit().remove(KEY_EXPIRES).remove("last_command_id").commit()
            Log.i(TAG, "temporary factory-reset permission expired and restriction restored")
        }
        return blocked
    }

    private fun scheduleExpiry(context: Context, expiresAt: Long) {
        val delay = (expiresAt - System.currentTimeMillis()).coerceAtLeast(1L)
        val request = OneTimeWorkRequestBuilder<FactoryResetAuthorizationExpiryWorker>()
            .setInitialDelay(delay, TimeUnit.MILLISECONDS)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(WORK_NAME, ExistingWorkPolicy.REPLACE, request)
    }
}

class FactoryResetAuthorizationExpiryWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val ok = FactoryResetAuthorization.expireIfDue(applicationContext, "TEMP_AUTH_EXPIRY_WORKER")
        return if (ok) Result.success() else Result.retry()
    }
}
'''
helper_path.write_text(helper, encoding="utf-8")

# Resume may keep the permission only until its signed expiry; boot always revokes it.
main = main_path.read_text(encoding="utf-8")
main_old = 'DeviceActions.ensureFactoryResetBlocked(this, "MAIN_ON_RESUME")'
main_new = 'FactoryResetAuthorization.enforceOnResume(this, "MAIN_ON_RESUME")'
if main.count(main_old) == 1:
    main = main.replace(main_old, main_new, 1)
elif main_new not in main:
    raise SystemExit("Could not locate the factory-reset resume guard.")
if "import com.credixcel.control.device.FactoryResetAuthorization" not in main:
    main = main.replace("import com.credixcel.control.device.DeviceActions", "import com.credixcel.control.device.DeviceActions\nimport com.credixcel.control.device.FactoryResetAuthorization", 1)

boot = boot_path.read_text(encoding="utf-8")
boot_old = 'com.credixcel.control.device.DeviceActions.ensureFactoryResetBlocked(context, "BOOT:$action")'
boot_new = 'com.credixcel.control.device.FactoryResetAuthorization.revokeOnBoot(context, "BOOT:$action")'
if boot.count(boot_old) == 1:
    boot = boot.replace(boot_old, boot_new, 1)
elif boot_new not in boot:
    raise SystemExit("Could not locate the boot factory-reset guard.")

# Bump only the APK release metadata generated by this workflow.
gradle = gradle_path.read_text(encoding="utf-8")
if 'versionCode = 104' not in gradle or 'versionName = "1.4.13-r5-visible-launcher-efrp"' not in gradle:
    raise SystemExit("Unexpected APK base version; refusing to overwrite release metadata.")
gradle = gradle.replace('versionCode = 104', 'versionCode = 105', 1)
gradle = gradle.replace('versionName = "1.4.13-r5-visible-launcher-efrp"', 'versionName = "1.4.13-r6-temporary-reset-auth"', 1)

api_path.write_text(api, encoding="utf-8")
service_path.write_text(service, encoding="utf-8")
main_path.write_text(main, encoding="utf-8")
boot_path.write_text(boot, encoding="utf-8")
gradle_path.write_text(gradle, encoding="utf-8")

# Fail closed if any required wiring is absent.
checks = {
    "claim_response_authorization": "val authorization: String? = null" in api,
    "fcm_action_handler": '"AUTHORIZE_FACTORY_RESET" -> {' in service and "applyTemporary" in service,
    "rsa_sha256_verification": 'Signature.getInstance("SHA256withRSA")' in helper,
    "device_and_command_binding": 'payload.optString("deviceId") != expectedDeviceId' in helper and 'payload.optString("commandId") != expectedCommandId' in helper,
    "android_id_binding": 'payload.optString("androidId") != androidId' in helper,
    "maximum_30_minute_window": "expiresAt - issuedAt > MAX_WINDOW_MS" in helper,
    "replay_protection": "RESET_AUTH_REPLAY_REJECTED" in helper,
    "temporary_permission_expiry_worker": "FactoryResetAuthorizationExpiryWorker" in helper,
    "resume_preserves_only_unexpired_authorization": main_new in main,
    "boot_revokes_temporary_authorization": boot_new in boot,
    "release_metadata": 'versionCode = 105' in gradle and '1.4.13-r6-temporary-reset-auth' in gradle,
}
for name, ok in checks.items():
    print("RESET_AUTH_" + name.upper() + "=" + ("PASS" if ok else "FAIL"))
if not all(checks.values()):
    raise SystemExit("Temporary factory-reset authorization integration failed.")
print("TEMPORARY_FACTORY_RESET_AUTH_R6=PASS")
