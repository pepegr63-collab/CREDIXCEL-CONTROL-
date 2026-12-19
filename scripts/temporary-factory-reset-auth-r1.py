#!/usr/bin/env python3
"""Apply the isolated, signed, time-limited factory-reset authorization to generated Android source."""
from pathlib import Path
import re, sys

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"
device = base / "device/DeviceActions.kt"
api = base / "network/Api.kt"
messaging = base / "messaging/CredixcelMessagingService.kt"
prefs = base / "data/Prefs.kt"
gradle = root / "android/app/build.gradle.kts"
manifest = root / "android/app/src/main/AndroidManifest.xml"

def replace_once(path, old, new, label):
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"{label}: marcador esperado una vez, encontrado {count}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")

# Preserve the signed reset window across normal kiosk/financing policy refreshes.
replace_once(
    device,
    '    /** Apply the non-FRP financing policies. FRP is deliberately not changed without verified Google account IDs. */\n    fun applyFinancingProtection(context: Context): Boolean {',
    '''    /** Maintain the factory-reset restriction unless a valid temporary server authorization is active. */
    private fun maintainFactoryResetPolicy(context: Context): Boolean {
        if (!isDeviceOwner(context)) return false
        val bootPrefs = context.createDeviceProtectedStorageContext()
            .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
        val active = bootPrefs.getBoolean("factory_reset_authorization_active", false)
        val bootInvalidated = bootPrefs.getBoolean("factory_reset_authorization_boot_invalidated", false)
        val expiresAt = bootPrefs.getLong("factory_reset_authorization_expires_at", 0L)
        val userManager = context.getSystemService(UserManager::class.java)
        return if (active && !bootInvalidated && expiresAt > System.currentTimeMillis()) {
            applyFactoryResetPolicy(context, false) &&
                !userManager.hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
        } else {
            applyFactoryResetPolicy(context, true) &&
                userManager.hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
        }
    }

    /** Apply the non-FRP financing policies. FRP is deliberately not changed without verified Google account IDs. */
    fun applyFinancingProtection(context: Context): Boolean {''',
    "insert reset authorization-aware policy helper"
)
replace_once(
    device,
    '        val reset = applyFactoryResetPolicy(context, true)\n        val safeBoot = applySafeBootPolicy(context, true)',
    '        val reset = maintainFactoryResetPolicy(context)\n        val safeBoot = applySafeBootPolicy(context, true)',
    "financing lock respects temporary reset authorization"
)
replace_once(
    device,
    '        val reset = applyFactoryResetPolicy(context, false)\n        val safeBoot = applySafeBootPolicy(context, false)',
    '        val reset = maintainFactoryResetPolicy(context)\n        val safeBoot = applySafeBootPolicy(context, false)',
    "financial release preserves active reset authorization"
)

# Claim response carries the server-signed, device-bound authorization token.
replace_once(
    api,
    'data class CommandClaimResponse(\n    val commandId: String,\n    val action: String\n)',
    'data class CommandClaimResponse(\n    val commandId: String,\n    val action: String,\n    val authorization: String? = null\n)',
    "command claim DTO"
)

# Add independent reset command execution; no MainActivity/Lock Task transition.
replace_once(
    messaging,
    '                    "PING" -> acknowledgeWithRetry(\n',
    '''                    "AUTHORIZE_FACTORY_RESET" -> {
                        val authorization = claimed.authorization
                        val activated = authorization != null &&
                            com.credixcel.control.device.FactoryResetAuthorization.activate(
                                this@CredixcelMessagingService, authorization, commandId, deviceId
                            )
                        acknowledgeWithRetry(
                            serviceApi,
                            CommandAckRequest(
                                deviceId, deviceToken, commandId, activated,
                                if (activated) "FACTORY_RESET_AUTHORIZED_30_MINUTES"
                                else "FACTORY_RESET_AUTHORIZATION_REJECTED_OR_POLICY_FAILED"
                            )
                        )
                    }
                    "PING" -> acknowledgeWithRetry(
''',
    "FCM factory reset command dispatch"
)

# Persist active state in credential-protected and device-protected preferences.
replace_once(
    prefs,
    '    var pendingCommandId: String?\n',
    '''    var factoryResetAuthorizationActive: Boolean
        get() = p.getBoolean("factory_reset_authorization_active", false) ||
            bootState.getBoolean("factory_reset_authorization_active", false)
        set(value) {
            p.edit().putBoolean("factory_reset_authorization_active", value).commit()
            bootState.edit().putBoolean("factory_reset_authorization_active", value).commit()
        }

    var pendingCommandId: String?
''',
    "factory reset authorization durable state"
)

# Version is bumped only after all source changes are applied.
gradleText = gradle.read_text(encoding="utf-8")
gradleText, codeCount = re.subn(r'(?m)^(\s*versionCode\s*=\s*)77\s*$', r'\g<1>80', gradleText)
gradleText, nameCount = re.subn(
    r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r10-unlock-resume"\s*$',
    r'\g<1>"1.4.12-temporary-factory-reset-r3"', gradleText
)
if codeCount != 1 or nameCount != 1:
    raise SystemExit(f"version bump failed: code={codeCount}, name={nameCount}")
gradle.write_text(gradleText, encoding="utf-8")

# Independent verifier and expiry worker. Signature verification uses the same
# dedicated Factory Reset RSA public key, with a strict purpose/domain-separated payload.
worker = base / "device/FactoryResetAuthorization.kt"
worker.write_text(r'''package com.credixcel.control.device

import android.content.Context
import android.os.UserManager
import android.provider.Settings
import android.util.Base64
import android.util.Log
import androidx.work.CoroutineWorker
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.credixcel.control.BootTrace
import org.json.JSONObject
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.concurrent.TimeUnit

object FactoryResetAuthorization {
    private const val TAG = "CREDIXCEL-RESET-AUTH"
    private const val MAX_WINDOW_MS = 30L * 60L * 1000L
    private const val PUBLIC_KEY =
        "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqnhb+UPJnKUk41fwAo9X0u0gf9Pw4yXvd9gT8UZyuwPXvR4T8v6kFA64QqIi6DBxiAZ0yTr8lN/03C/KvZx5rUL7h7bUDZrOqo9wEp6hPk967bXpbb+/Lbs7wWuI/Na8/wHkUCwgZ+eoXX3z5FiKZ4UPIIZWtfi0lDgfawflqXTpxMv6qAKpw5XI2Kk4BK0KWZMyeK6/Voj3SuoVXn0NR3pEhjvCsolkrB3TpP7eCMV9nR9TR1/+cajaunB+OlUsJg3aQ8glQkQ27TeKTcUfSWP04tsm/bTsUQTa+dRcMQkHUaTr4UDGQUxSCM5PNmyFTM0jMCheZDU/80moXlJrcwIDAQAB"

    fun activate(context: Context, raw: String, commandId: String, deviceId: String): Boolean {
        if (!DeviceActions.isDeviceOwner(context)) return false
        return runCatching {
            require(raw.length in 80..4096)
            val parts = raw.split(".")
            require(parts.size == 2)
            val payloadBytes = java.util.Base64.getUrlDecoder().decode(parts[0])
            val signatureBytes = java.util.Base64.getUrlDecoder().decode(parts[1])
            val keyBytes = Base64.decode(PUBLIC_KEY, Base64.DEFAULT)
            val key = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(keyBytes))
            val verifier = Signature.getInstance("SHA256withRSA")
            verifier.initVerify(key)
            verifier.update(parts[0].toByteArray(Charsets.UTF_8))
            require(verifier.verify(signatureBytes)) { "Firma inválida" }

            val payload = JSONObject(String(payloadBytes, Charsets.UTF_8))
            val issuedAt = payload.optLong("issuedAt", 0L)
            val expiresAt = payload.optLong("expiresAt", 0L)
            val now = System.currentTimeMillis()
            val localAndroidId = Settings.Secure.getString(
                context.contentResolver, Settings.Secure.ANDROID_ID
            ) ?: ""
            require(payload.optInt("v") == 1)
            require(payload.optString("iss") == "CREDIXCEL-Control")
            require(payload.optString("aud") == "CREDIXCEL-Android")
            require(payload.optString("purpose") == "FACTORY_RESET_AUTHORIZATION")
            require(payload.optString("deviceId") == deviceId)
            require(payload.optString("commandId") == commandId)
            require(payload.optString("androidId") == localAndroidId && localAndroidId.isNotBlank())
            require(payload.optString("jti").isNotBlank())
            require(issuedAt > 0L && issuedAt <= now + 120_000L)
            require(expiresAt > now && expiresAt > issuedAt && expiresAt - issuedAt <= MAX_WINDOW_MS)

            // Schedule expiry and persist the boot fail-safe BEFORE removing the policy.
            // A process crash at any point therefore cannot leave the reset restriction open
            // without a durable expiry worker or a boot-time restoration marker.
            val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                .setInitialDelay(expiresAt - now, TimeUnit.MILLISECONDS)
                .setInputData(Data.Builder().putString("deviceId", deviceId).build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                "credixcel-factory-reset-expiry-$deviceId",
                ExistingWorkPolicy.REPLACE,
                request
            ).result.get()

            val prefs = context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
            require(prefs.edit()
                .putBoolean("factory_reset_authorization_active", true)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .putLong("factory_reset_authorization_expires_at", expiresAt)
                .commit())
            require(context.createDeviceProtectedStorageContext()
                .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
                .edit()
                .putBoolean("factory_reset_authorization_active", true)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .putLong("factory_reset_authorization_expires_at", expiresAt)
                .commit())

            require(DeviceActions.applyFactoryResetPolicy(context, false))
            val userManager = context.getSystemService(UserManager::class.java)
            require(!userManager.hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)) {
                "Android no confirmó la retirada temporal de la restricción"
            }
            BootTrace.record(context, "FACTORY_RESET_AUTH_ACTIVE expiresAt=$expiresAt commandId=$commandId")
            Log.i(TAG, "Temporary factory-reset authorization activated for device=$deviceId")
            true
        }.getOrElse {
            Log.e(TAG, "Factory-reset authorization rejected; restriction remains or is restored", it)
            // A failed activation must never leave a persisted grant that a later policy
            // refresh could reopen. Mark it invalid before trying to restore the restriction.
            context.createDeviceProtectedStorageContext()
                .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
                .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
            context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
                .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
            val restored = runCatching { DeviceActions.applyFactoryResetPolicy(context, true) }.getOrDefault(false)
            val restrictionConfirmed = runCatching {
                context.getSystemService(UserManager::class.java)
                    .hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
            }.getOrDefault(false)
            if (restored && restrictionConfirmed) {
                clearState(context, deviceId)
            } else {
                Log.e(TAG, "Factory-reset restriction restoration failed; scheduling immediate retry")
                val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                    .setInitialDelay(0L, TimeUnit.MILLISECONDS)
                    .setInputData(Data.Builder().putString("deviceId", deviceId).build())
                    .build()
                WorkManager.getInstance(context).enqueueUniqueWork(
                    "credixcel-factory-reset-failed-activation-$deviceId",
                    ExistingWorkPolicy.REPLACE,
                    request
                )
            }
            false
        }
    }

    fun enforceAtBoot(context: Context) {
        val bootPrefs = context.createDeviceProtectedStorageContext()
            .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
        if (!bootPrefs.getBoolean("factory_reset_authorization_active", false)) return
        // Invalidate the grant BEFORE attempting policy restoration. If Android
        // temporarily refuses the restriction change, normal policy refreshes must
        // remain fail-closed and must never reopen the reboot-invalidated window.
        bootPrefs.edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
        context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
            .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
        val restored = DeviceActions.applyFactoryResetPolicy(context, true)
        if (restored) {
            clearState(context, "")
            BootTrace.record(context, "FACTORY_RESET_AUTH_REVOKED_ON_BOOT")
        } else {
            Log.e(TAG, "Could not restore factory-reset restriction during boot; scheduling retry")
            val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                .setInitialDelay(0L, TimeUnit.MILLISECONDS)
                .setInputData(Data.Builder().putString("deviceId", "boot-recovery").build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                "credixcel-factory-reset-boot-restore",
                ExistingWorkPolicy.REPLACE,
                request
            )
        }
    }

    internal fun clearState(context: Context, deviceId: String) {
        runCatching {
            context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
                .edit()
                .putBoolean("factory_reset_authorization_active", false)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .remove("factory_reset_authorization_expires_at")
                .commit()
        }
        context.createDeviceProtectedStorageContext()
            .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
            .edit()
            .putBoolean("factory_reset_authorization_active", false)
            .putBoolean("factory_reset_authorization_boot_invalidated", false)
            .remove("factory_reset_authorization_expires_at")
            .commit()
        if (deviceId.isNotBlank()) {
            runCatching {
                WorkManager.getInstance(context).cancelUniqueWork("credixcel-factory-reset-expiry-$deviceId")
            }
        }
    }
}

class FactoryResetExpiryWorker(
    context: Context,
    params: WorkerParameters
) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val deviceId = inputData.getString("deviceId").orEmpty()
        if (!DeviceActions.isDeviceOwner(applicationContext)) return Result.retry()
        val restored = DeviceActions.applyFactoryResetPolicy(applicationContext, true)
        val confirmed = runCatching {
            applicationContext.getSystemService(UserManager::class.java)
                .hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
        }.getOrDefault(false)
        return if (restored && confirmed) {
            FactoryResetAuthorization.clearState(applicationContext, "")
            BootTrace.record(applicationContext, "FACTORY_RESET_AUTH_EXPIRED_AND_RESTRICTED")
            Result.success()
        } else {
            Log.e("CREDIXCEL-RESET-AUTH", "Expiry worker could not verify restriction restoration")
            Result.retry()
        }
    }
}
''', encoding="utf-8")

# Enforce fail-closed behavior as soon as Android broadcasts boot completion.
boot = base / "boot/CredixcelBootReceiver.kt"
replace_once(
    boot,
    '        if (action != Intent.ACTION_USER_PRESENT && action != Intent.ACTION_BOOT_COMPLETED) return\n',
    '''        if (action != Intent.ACTION_USER_PRESENT && action != Intent.ACTION_BOOT_COMPLETED) return
        if (action == Intent.ACTION_BOOT_COMPLETED) {
            com.credixcel.control.device.FactoryResetAuthorization.enforceAtBoot(context)
        }
''',
    "boot-time factory reset fail-closed enforcement"
)

print("PASS: signed 30-minute factory-reset authorization, expiry worker, boot fail-closed guard, and financial-UNLOCK separation applied.")
, r'\g<1>80', gradleText)
gradleText, nameCount = re.subn(
    r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r10-unlock-resume"\s*$',
    r'\g<1>"1.4.12-temporary-factory-reset-r3"', gradleText
)
if codeCount != 1 or nameCount != 1:
    raise SystemExit(f"version bump failed: code={codeCount}, name={nameCount}")
gradle.write_text(gradleText, encoding="utf-8")

# Independent verifier and expiry worker. Signature verification uses the same
# dedicated Factory Reset RSA public key, with a strict purpose/domain-separated payload.
worker = base / "device/FactoryResetAuthorization.kt"
worker.write_text(r'''package com.credixcel.control.device

import android.content.Context
import android.os.UserManager
import android.provider.Settings
import android.util.Base64
import android.util.Log
import androidx.work.CoroutineWorker
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.credixcel.control.BootTrace
import org.json.JSONObject
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.concurrent.TimeUnit

object FactoryResetAuthorization {
    private const val TAG = "CREDIXCEL-RESET-AUTH"
    private const val MAX_WINDOW_MS = 30L * 60L * 1000L
    private const val PUBLIC_KEY =
        "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqnhb+UPJnKUk41fwAo9X0u0gf9Pw4yXvd9gT8UZyuwPXvR4T8v6kFA64QqIi6DBxiAZ0yTr8lN/03C/KvZx5rUL7h7bUDZrOqo9wEp6hPk967bXpbb+/Lbs7wWuI/Na8/wHkUCwgZ+eoXX3z5FiKZ4UPIIZWtfi0lDgfawflqXTpxMv6qAKpw5XI2Kk4BK0KWZMyeK6/Voj3SuoVXn0NR3pEhjvCsolkrB3TpP7eCMV9nR9TR1/+cajaunB+OlUsJg3aQ8glQkQ27TeKTcUfSWP04tsm/bTsUQTa+dRcMQkHUaTr4UDGQUxSCM5PNmyFTM0jMCheZDU/80moXlJrcwIDAQAB"

    fun activate(context: Context, raw: String, commandId: String, deviceId: String): Boolean {
        if (!DeviceActions.isDeviceOwner(context)) return false
        return runCatching {
            require(raw.length in 80..4096)
            val parts = raw.split(".")
            require(parts.size == 2)
            val payloadBytes = java.util.Base64.getUrlDecoder().decode(parts[0])
            val signatureBytes = java.util.Base64.getUrlDecoder().decode(parts[1])
            val keyBytes = Base64.decode(PUBLIC_KEY, Base64.DEFAULT)
            val key = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(keyBytes))
            val verifier = Signature.getInstance("SHA256withRSA")
            verifier.initVerify(key)
            verifier.update(parts[0].toByteArray(Charsets.UTF_8))
            require(verifier.verify(signatureBytes)) { "Firma inválida" }

            val payload = JSONObject(String(payloadBytes, Charsets.UTF_8))
            val issuedAt = payload.optLong("issuedAt", 0L)
            val expiresAt = payload.optLong("expiresAt", 0L)
            val now = System.currentTimeMillis()
            val localAndroidId = Settings.Secure.getString(
                context.contentResolver, Settings.Secure.ANDROID_ID
            ) ?: ""
            require(payload.optInt("v") == 1)
            require(payload.optString("iss") == "CREDIXCEL-Control")
            require(payload.optString("aud") == "CREDIXCEL-Android")
            require(payload.optString("purpose") == "FACTORY_RESET_AUTHORIZATION")
            require(payload.optString("deviceId") == deviceId)
            require(payload.optString("commandId") == commandId)
            require(payload.optString("androidId") == localAndroidId && localAndroidId.isNotBlank())
            require(payload.optString("jti").isNotBlank())
            require(issuedAt > 0L && issuedAt <= now + 120_000L)
            require(expiresAt > now && expiresAt > issuedAt && expiresAt - issuedAt <= MAX_WINDOW_MS)

            // Schedule expiry and persist the boot fail-safe BEFORE removing the policy.
            // A process crash at any point therefore cannot leave the reset restriction open
            // without a durable expiry worker or a boot-time restoration marker.
            val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                .setInitialDelay(expiresAt - now, TimeUnit.MILLISECONDS)
                .setInputData(Data.Builder().putString("deviceId", deviceId).build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                "credixcel-factory-reset-expiry-$deviceId",
                ExistingWorkPolicy.REPLACE,
                request
            ).result.get()

            val prefs = context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
            require(prefs.edit()
                .putBoolean("factory_reset_authorization_active", true)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .putLong("factory_reset_authorization_expires_at", expiresAt)
                .commit())
            require(context.createDeviceProtectedStorageContext()
                .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
                .edit()
                .putBoolean("factory_reset_authorization_active", true)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .putLong("factory_reset_authorization_expires_at", expiresAt)
                .commit())

            require(DeviceActions.applyFactoryResetPolicy(context, false))
            val userManager = context.getSystemService(UserManager::class.java)
            require(!userManager.hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)) {
                "Android no confirmó la retirada temporal de la restricción"
            }
            BootTrace.record(context, "FACTORY_RESET_AUTH_ACTIVE expiresAt=$expiresAt commandId=$commandId")
            Log.i(TAG, "Temporary factory-reset authorization activated for device=$deviceId")
            true
        }.getOrElse {
            Log.e(TAG, "Factory-reset authorization rejected; restriction remains or is restored", it)
            // A failed activation must never leave a persisted grant that a later policy
            // refresh could reopen. Mark it invalid before trying to restore the restriction.
            context.createDeviceProtectedStorageContext()
                .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
                .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
            context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
                .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
            val restored = runCatching { DeviceActions.applyFactoryResetPolicy(context, true) }.getOrDefault(false)
            val restrictionConfirmed = runCatching {
                context.getSystemService(UserManager::class.java)
                    .hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
            }.getOrDefault(false)
            if (restored && restrictionConfirmed) {
                clearState(context, deviceId)
            } else {
                Log.e(TAG, "Factory-reset restriction restoration failed; scheduling immediate retry")
                val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                    .setInitialDelay(0L, TimeUnit.MILLISECONDS)
                    .setInputData(Data.Builder().putString("deviceId", deviceId).build())
                    .build()
                WorkManager.getInstance(context).enqueueUniqueWork(
                    "credixcel-factory-reset-failed-activation-$deviceId",
                    ExistingWorkPolicy.REPLACE,
                    request
                )
            }
            false
        }
    }

    fun enforceAtBoot(context: Context) {
        val bootPrefs = context.createDeviceProtectedStorageContext()
            .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
        if (!bootPrefs.getBoolean("factory_reset_authorization_active", false)) return
        // Invalidate the grant BEFORE attempting policy restoration. If Android
        // temporarily refuses the restriction change, normal policy refreshes must
        // remain fail-closed and must never reopen the reboot-invalidated window.
        bootPrefs.edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
        context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
            .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
        val restored = DeviceActions.applyFactoryResetPolicy(context, true)
        if (restored) {
            clearState(context, "")
            BootTrace.record(context, "FACTORY_RESET_AUTH_REVOKED_ON_BOOT")
        } else {
            Log.e(TAG, "Could not restore factory-reset restriction during boot; scheduling retry")
            val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                .setInitialDelay(0L, TimeUnit.MILLISECONDS)
                .setInputData(Data.Builder().putString("deviceId", "boot-recovery").build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                "credixcel-factory-reset-boot-restore",
                ExistingWorkPolicy.REPLACE,
                request
            )
        }
    }

    internal fun clearState(context: Context, deviceId: String) {
        runCatching {
            context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
                .edit()
                .putBoolean("factory_reset_authorization_active", false)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .remove("factory_reset_authorization_expires_at")
                .commit()
        }
        context.createDeviceProtectedStorageContext()
            .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
            .edit()
            .putBoolean("factory_reset_authorization_active", false)
            .putBoolean("factory_reset_authorization_boot_invalidated", false)
            .remove("factory_reset_authorization_expires_at")
            .commit()
        if (deviceId.isNotBlank()) {
            runCatching {
                WorkManager.getInstance(context).cancelUniqueWork("credixcel-factory-reset-expiry-$deviceId")
            }
        }
    }
}

class FactoryResetExpiryWorker(
    context: Context,
    params: WorkerParameters
) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val deviceId = inputData.getString("deviceId").orEmpty()
        if (!DeviceActions.isDeviceOwner(applicationContext)) return Result.retry()
        val restored = DeviceActions.applyFactoryResetPolicy(applicationContext, true)
        val confirmed = runCatching {
            applicationContext.getSystemService(UserManager::class.java)
                .hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
        }.getOrDefault(false)
        return if (restored && confirmed) {
            FactoryResetAuthorization.clearState(applicationContext, "")
            BootTrace.record(applicationContext, "FACTORY_RESET_AUTH_EXPIRED_AND_RESTRICTED")
            Result.success()
        } else {
            Log.e("CREDIXCEL-RESET-AUTH", "Expiry worker could not verify restriction restoration")
            Result.retry()
        }
    }
}
''', encoding="utf-8")

# Enforce fail-closed behavior as soon as Android broadcasts boot completion.
boot = base / "boot/CredixcelBootReceiver.kt"
replace_once(
    boot,
    '        if (action != Intent.ACTION_USER_PRESENT && action != Intent.ACTION_BOOT_COMPLETED) return\n',
    '''        if (action != Intent.ACTION_USER_PRESENT && action != Intent.ACTION_BOOT_COMPLETED) return
        if (action == Intent.ACTION_BOOT_COMPLETED) {
            com.credixcel.control.device.FactoryResetAuthorization.enforceAtBoot(context)
        }
''',
    "boot-time factory reset fail-closed enforcement"
)

print("PASS: signed 30-minute factory-reset authorization, expiry worker, boot fail-closed guard, and financial-UNLOCK separation applied.")
, r'\g<1>80', gradleText)
gradleText, nameCount = re.subn(
    r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r10-unlock-resume"\s*$',
    r'\g<1>"1.4.12-temporary-factory-reset-r3"', gradleText
)
if codeCount != 1 or nameCount != 1:
    raise SystemExit(f"version bump failed: code={codeCount}, name={nameCount}")
gradle.write_text(gradleText, encoding="utf-8")

# Independent verifier and expiry worker. Signature verification uses the same
# dedicated Factory Reset RSA public key, with a strict purpose/domain-separated payload.
worker = base / "device/FactoryResetAuthorization.kt"
worker.write_text(r'''package com.credixcel.control.device

import android.content.Context
import android.os.UserManager
import android.provider.Settings
import android.util.Base64
import android.util.Log
import androidx.work.CoroutineWorker
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.credixcel.control.BootTrace
import org.json.JSONObject
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.concurrent.TimeUnit

object FactoryResetAuthorization {
    private const val TAG = "CREDIXCEL-RESET-AUTH"
    private const val MAX_WINDOW_MS = 30L * 60L * 1000L
    private const val PUBLIC_KEY =
        "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqnhb+UPJnKUk41fwAo9X0u0gf9Pw4yXvd9gT8UZyuwPXvR4T8v6kFA64QqIi6DBxiAZ0yTr8lN/03C/KvZx5rUL7h7bUDZrOqo9wEp6hPk967bXpbb+/Lbs7wWuI/Na8/wHkUCwgZ+eoXX3z5FiKZ4UPIIZWtfi0lDgfawflqXTpxMv6qAKpw5XI2Kk4BK0KWZMyeK6/Voj3SuoVXn0NR3pEhjvCsolkrB3TpP7eCMV9nR9TR1/+cajaunB+OlUsJg3aQ8glQkQ27TeKTcUfSWP04tsm/bTsUQTa+dRcMQkHUaTr4UDGQUxSCM5PNmyFTM0jMCheZDU/80moXlJrcwIDAQAB"

    fun activate(context: Context, raw: String, commandId: String, deviceId: String): Boolean {
        if (!DeviceActions.isDeviceOwner(context)) return false
        return runCatching {
            require(raw.length in 80..4096)
            val parts = raw.split(".")
            require(parts.size == 2)
            val payloadBytes = java.util.Base64.getUrlDecoder().decode(parts[0])
            val signatureBytes = java.util.Base64.getUrlDecoder().decode(parts[1])
            val keyBytes = Base64.decode(PUBLIC_KEY, Base64.DEFAULT)
            val key = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(keyBytes))
            val verifier = Signature.getInstance("SHA256withRSA")
            verifier.initVerify(key)
            verifier.update(parts[0].toByteArray(Charsets.UTF_8))
            require(verifier.verify(signatureBytes)) { "Firma inválida" }

            val payload = JSONObject(String(payloadBytes, Charsets.UTF_8))
            val issuedAt = payload.optLong("issuedAt", 0L)
            val expiresAt = payload.optLong("expiresAt", 0L)
            val now = System.currentTimeMillis()
            val localAndroidId = Settings.Secure.getString(
                context.contentResolver, Settings.Secure.ANDROID_ID
            ) ?: ""
            require(payload.optInt("v") == 1)
            require(payload.optString("iss") == "CREDIXCEL-Control")
            require(payload.optString("aud") == "CREDIXCEL-Android")
            require(payload.optString("purpose") == "FACTORY_RESET_AUTHORIZATION")
            require(payload.optString("deviceId") == deviceId)
            require(payload.optString("commandId") == commandId)
            require(payload.optString("androidId") == localAndroidId && localAndroidId.isNotBlank())
            require(payload.optString("jti").isNotBlank())
            require(issuedAt > 0L && issuedAt <= now + 120_000L)
            require(expiresAt > now && expiresAt > issuedAt && expiresAt - issuedAt <= MAX_WINDOW_MS)

            // Schedule expiry and persist the boot fail-safe BEFORE removing the policy.
            // A process crash at any point therefore cannot leave the reset restriction open
            // without a durable expiry worker or a boot-time restoration marker.
            val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                .setInitialDelay(expiresAt - now, TimeUnit.MILLISECONDS)
                .setInputData(Data.Builder().putString("deviceId", deviceId).build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                "credixcel-factory-reset-expiry-$deviceId",
                ExistingWorkPolicy.REPLACE,
                request
            ).result.get()

            val prefs = context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
            require(prefs.edit()
                .putBoolean("factory_reset_authorization_active", true)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .putLong("factory_reset_authorization_expires_at", expiresAt)
                .commit())
            require(context.createDeviceProtectedStorageContext()
                .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
                .edit()
                .putBoolean("factory_reset_authorization_active", true)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .putLong("factory_reset_authorization_expires_at", expiresAt)
                .commit())

            require(DeviceActions.applyFactoryResetPolicy(context, false))
            val userManager = context.getSystemService(UserManager::class.java)
            require(!userManager.hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)) {
                "Android no confirmó la retirada temporal de la restricción"
            }
            BootTrace.record(context, "FACTORY_RESET_AUTH_ACTIVE expiresAt=$expiresAt commandId=$commandId")
            Log.i(TAG, "Temporary factory-reset authorization activated for device=$deviceId")
            true
        }.getOrElse {
            Log.e(TAG, "Factory-reset authorization rejected; restriction remains or is restored", it)
            // A failed activation must never leave a persisted grant that a later policy
            // refresh could reopen. Mark it invalid before trying to restore the restriction.
            context.createDeviceProtectedStorageContext()
                .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
                .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
            context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
                .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
            val restored = runCatching { DeviceActions.applyFactoryResetPolicy(context, true) }.getOrDefault(false)
            val restrictionConfirmed = runCatching {
                context.getSystemService(UserManager::class.java)
                    .hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
            }.getOrDefault(false)
            if (restored && restrictionConfirmed) {
                clearState(context, deviceId)
            } else {
                Log.e(TAG, "Factory-reset restriction restoration failed; scheduling immediate retry")
                val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                    .setInitialDelay(0L, TimeUnit.MILLISECONDS)
                    .setInputData(Data.Builder().putString("deviceId", deviceId).build())
                    .build()
                WorkManager.getInstance(context).enqueueUniqueWork(
                    "credixcel-factory-reset-failed-activation-$deviceId",
                    ExistingWorkPolicy.REPLACE,
                    request
                )
            }
            false
        }
    }

    fun enforceAtBoot(context: Context) {
        val bootPrefs = context.createDeviceProtectedStorageContext()
            .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
        if (!bootPrefs.getBoolean("factory_reset_authorization_active", false)) return
        // Invalidate the grant BEFORE attempting policy restoration. If Android
        // temporarily refuses the restriction change, normal policy refreshes must
        // remain fail-closed and must never reopen the reboot-invalidated window.
        bootPrefs.edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
        context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
            .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
        val restored = DeviceActions.applyFactoryResetPolicy(context, true)
        if (restored) {
            clearState(context, "")
            BootTrace.record(context, "FACTORY_RESET_AUTH_REVOKED_ON_BOOT")
        } else {
            Log.e(TAG, "Could not restore factory-reset restriction during boot; scheduling retry")
            val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                .setInitialDelay(0L, TimeUnit.MILLISECONDS)
                .setInputData(Data.Builder().putString("deviceId", "boot-recovery").build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                "credixcel-factory-reset-boot-restore",
                ExistingWorkPolicy.REPLACE,
                request
            )
        }
    }

    internal fun clearState(context: Context, deviceId: String) {
        runCatching {
            context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
                .edit()
                .putBoolean("factory_reset_authorization_active", false)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .remove("factory_reset_authorization_expires_at")
                .commit()
        }
        context.createDeviceProtectedStorageContext()
            .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
            .edit()
            .putBoolean("factory_reset_authorization_active", false)
            .putBoolean("factory_reset_authorization_boot_invalidated", false)
            .remove("factory_reset_authorization_expires_at")
            .commit()
        if (deviceId.isNotBlank()) {
            runCatching {
                WorkManager.getInstance(context).cancelUniqueWork("credixcel-factory-reset-expiry-$deviceId")
            }
        }
    }
}

class FactoryResetExpiryWorker(
    context: Context,
    params: WorkerParameters
) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val deviceId = inputData.getString("deviceId").orEmpty()
        if (!DeviceActions.isDeviceOwner(applicationContext)) return Result.retry()
        val restored = DeviceActions.applyFactoryResetPolicy(applicationContext, true)
        val confirmed = runCatching {
            applicationContext.getSystemService(UserManager::class.java)
                .hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
        }.getOrDefault(false)
        return if (restored && confirmed) {
            FactoryResetAuthorization.clearState(applicationContext, "")
            BootTrace.record(applicationContext, "FACTORY_RESET_AUTH_EXPIRED_AND_RESTRICTED")
            Result.success()
        } else {
            Log.e("CREDIXCEL-RESET-AUTH", "Expiry worker could not verify restriction restoration")
            Result.retry()
        }
    }
}
''', encoding="utf-8")

# Enforce fail-closed behavior as soon as Android broadcasts boot completion.
boot = base / "boot/CredixcelBootReceiver.kt"
replace_once(
    boot,
    '        if (action != Intent.ACTION_USER_PRESENT && action != Intent.ACTION_BOOT_COMPLETED) return\n',
    '''        if (action != Intent.ACTION_USER_PRESENT && action != Intent.ACTION_BOOT_COMPLETED) return
        if (action == Intent.ACTION_BOOT_COMPLETED) {
            com.credixcel.control.device.FactoryResetAuthorization.enforceAtBoot(context)
        }
''',
    "boot-time factory reset fail-closed enforcement"
)

print("PASS: signed 30-minute factory-reset authorization, expiry worker, boot fail-closed guard, and financial-UNLOCK separation applied.")
, r'\g<1>80', gradleText)
gradleText, nameCount = re.subn(
    r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r10-unlock-resume"\s*$',
    r'\g<1>"1.4.12-temporary-factory-reset-r3"', gradleText
)
if codeCount != 1 or nameCount != 1:
    raise SystemExit(f"version bump failed: code={codeCount}, name={nameCount}")
gradle.write_text(gradleText, encoding="utf-8")

# Independent verifier and expiry worker. Signature verification uses the same
# dedicated Factory Reset RSA public key, with a strict purpose/domain-separated payload.
worker = base / "device/FactoryResetAuthorization.kt"
worker.write_text(r'''package com.credixcel.control.device

import android.content.Context
import android.os.UserManager
import android.provider.Settings
import android.util.Base64
import android.util.Log
import androidx.work.CoroutineWorker
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.credixcel.control.BootTrace
import org.json.JSONObject
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.concurrent.TimeUnit

object FactoryResetAuthorization {
    private const val TAG = "CREDIXCEL-RESET-AUTH"
    private const val MAX_WINDOW_MS = 30L * 60L * 1000L
    private const val PUBLIC_KEY =
        "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqnhb+UPJnKUk41fwAo9X0u0gf9Pw4yXvd9gT8UZyuwPXvR4T8v6kFA64QqIi6DBxiAZ0yTr8lN/03C/KvZx5rUL7h7bUDZrOqo9wEp6hPk967bXpbb+/Lbs7wWuI/Na8/wHkUCwgZ+eoXX3z5FiKZ4UPIIZWtfi0lDgfawflqXTpxMv6qAKpw5XI2Kk4BK0KWZMyeK6/Voj3SuoVXn0NR3pEhjvCsolkrB3TpP7eCMV9nR9TR1/+cajaunB+OlUsJg3aQ8glQkQ27TeKTcUfSWP04tsm/bTsUQTa+dRcMQkHUaTr4UDGQUxSCM5PNmyFTM0jMCheZDU/80moXlJrcwIDAQAB"

    fun activate(context: Context, raw: String, commandId: String, deviceId: String): Boolean {
        if (!DeviceActions.isDeviceOwner(context)) return false
        return runCatching {
            require(raw.length in 80..4096)
            val parts = raw.split(".")
            require(parts.size == 2)
            val payloadBytes = java.util.Base64.getUrlDecoder().decode(parts[0])
            val signatureBytes = java.util.Base64.getUrlDecoder().decode(parts[1])
            val keyBytes = Base64.decode(PUBLIC_KEY, Base64.DEFAULT)
            val key = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(keyBytes))
            val verifier = Signature.getInstance("SHA256withRSA")
            verifier.initVerify(key)
            verifier.update(parts[0].toByteArray(Charsets.UTF_8))
            require(verifier.verify(signatureBytes)) { "Firma inválida" }

            val payload = JSONObject(String(payloadBytes, Charsets.UTF_8))
            val issuedAt = payload.optLong("issuedAt", 0L)
            val expiresAt = payload.optLong("expiresAt", 0L)
            val now = System.currentTimeMillis()
            val localAndroidId = Settings.Secure.getString(
                context.contentResolver, Settings.Secure.ANDROID_ID
            ) ?: ""
            require(payload.optInt("v") == 1)
            require(payload.optString("iss") == "CREDIXCEL-Control")
            require(payload.optString("aud") == "CREDIXCEL-Android")
            require(payload.optString("purpose") == "FACTORY_RESET_AUTHORIZATION")
            require(payload.optString("deviceId") == deviceId)
            require(payload.optString("commandId") == commandId)
            require(payload.optString("androidId") == localAndroidId && localAndroidId.isNotBlank())
            require(payload.optString("jti").isNotBlank())
            require(issuedAt > 0L && issuedAt <= now + 120_000L)
            require(expiresAt > now && expiresAt > issuedAt && expiresAt - issuedAt <= MAX_WINDOW_MS)

            // Schedule expiry and persist the boot fail-safe BEFORE removing the policy.
            // A process crash at any point therefore cannot leave the reset restriction open
            // without a durable expiry worker or a boot-time restoration marker.
            val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                .setInitialDelay(expiresAt - now, TimeUnit.MILLISECONDS)
                .setInputData(Data.Builder().putString("deviceId", deviceId).build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                "credixcel-factory-reset-expiry-$deviceId",
                ExistingWorkPolicy.REPLACE,
                request
            ).result.get()

            val prefs = context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
            require(prefs.edit()
                .putBoolean("factory_reset_authorization_active", true)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .putLong("factory_reset_authorization_expires_at", expiresAt)
                .commit())
            require(context.createDeviceProtectedStorageContext()
                .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
                .edit()
                .putBoolean("factory_reset_authorization_active", true)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .putLong("factory_reset_authorization_expires_at", expiresAt)
                .commit())

            require(DeviceActions.applyFactoryResetPolicy(context, false))
            val userManager = context.getSystemService(UserManager::class.java)
            require(!userManager.hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)) {
                "Android no confirmó la retirada temporal de la restricción"
            }
            BootTrace.record(context, "FACTORY_RESET_AUTH_ACTIVE expiresAt=$expiresAt commandId=$commandId")
            Log.i(TAG, "Temporary factory-reset authorization activated for device=$deviceId")
            true
        }.getOrElse {
            Log.e(TAG, "Factory-reset authorization rejected; restriction remains or is restored", it)
            // A failed activation must never leave a persisted grant that a later policy
            // refresh could reopen. Mark it invalid before trying to restore the restriction.
            context.createDeviceProtectedStorageContext()
                .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
                .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
            context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
                .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
            val restored = runCatching { DeviceActions.applyFactoryResetPolicy(context, true) }.getOrDefault(false)
            val restrictionConfirmed = runCatching {
                context.getSystemService(UserManager::class.java)
                    .hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
            }.getOrDefault(false)
            if (restored && restrictionConfirmed) {
                clearState(context, deviceId)
            } else {
                Log.e(TAG, "Factory-reset restriction restoration failed; scheduling immediate retry")
                val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                    .setInitialDelay(0L, TimeUnit.MILLISECONDS)
                    .setInputData(Data.Builder().putString("deviceId", deviceId).build())
                    .build()
                WorkManager.getInstance(context).enqueueUniqueWork(
                    "credixcel-factory-reset-failed-activation-$deviceId",
                    ExistingWorkPolicy.REPLACE,
                    request
                )
            }
            false
        }
    }

    fun enforceAtBoot(context: Context) {
        val bootPrefs = context.createDeviceProtectedStorageContext()
            .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
        if (!bootPrefs.getBoolean("factory_reset_authorization_active", false)) return
        // Invalidate the grant BEFORE attempting policy restoration. If Android
        // temporarily refuses the restriction change, normal policy refreshes must
        // remain fail-closed and must never reopen the reboot-invalidated window.
        bootPrefs.edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
        context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
            .edit().putBoolean("factory_reset_authorization_boot_invalidated", true).commit()
        val restored = DeviceActions.applyFactoryResetPolicy(context, true)
        if (restored) {
            clearState(context, "")
            BootTrace.record(context, "FACTORY_RESET_AUTH_REVOKED_ON_BOOT")
        } else {
            Log.e(TAG, "Could not restore factory-reset restriction during boot; scheduling retry")
            val request = OneTimeWorkRequestBuilder<FactoryResetExpiryWorker>()
                .setInitialDelay(0L, TimeUnit.MILLISECONDS)
                .setInputData(Data.Builder().putString("deviceId", "boot-recovery").build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                "credixcel-factory-reset-boot-restore",
                ExistingWorkPolicy.REPLACE,
                request
            )
        }
    }

    internal fun clearState(context: Context, deviceId: String) {
        runCatching {
            context.getSharedPreferences("credixcel", Context.MODE_PRIVATE)
                .edit()
                .putBoolean("factory_reset_authorization_active", false)
                .putBoolean("factory_reset_authorization_boot_invalidated", false)
                .remove("factory_reset_authorization_expires_at")
                .commit()
        }
        context.createDeviceProtectedStorageContext()
            .getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
            .edit()
            .putBoolean("factory_reset_authorization_active", false)
            .putBoolean("factory_reset_authorization_boot_invalidated", false)
            .remove("factory_reset_authorization_expires_at")
            .commit()
        if (deviceId.isNotBlank()) {
            runCatching {
                WorkManager.getInstance(context).cancelUniqueWork("credixcel-factory-reset-expiry-$deviceId")
            }
        }
    }
}

class FactoryResetExpiryWorker(
    context: Context,
    params: WorkerParameters
) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val deviceId = inputData.getString("deviceId").orEmpty()
        if (!DeviceActions.isDeviceOwner(applicationContext)) return Result.retry()
        val restored = DeviceActions.applyFactoryResetPolicy(applicationContext, true)
        val confirmed = runCatching {
            applicationContext.getSystemService(UserManager::class.java)
                .hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
        }.getOrDefault(false)
        return if (restored && confirmed) {
            FactoryResetAuthorization.clearState(applicationContext, "")
            BootTrace.record(applicationContext, "FACTORY_RESET_AUTH_EXPIRED_AND_RESTRICTED")
            Result.success()
        } else {
            Log.e("CREDIXCEL-RESET-AUTH", "Expiry worker could not verify restriction restoration")
            Result.retry()
        }
    }
}
''', encoding="utf-8")

# Enforce fail-closed behavior as soon as Android broadcasts boot completion.
boot = base / "boot/CredixcelBootReceiver.kt"
replace_once(
    boot,
    '        if (action != Intent.ACTION_USER_PRESENT && action != Intent.ACTION_BOOT_COMPLETED) return\n',
    '''        if (action != Intent.ACTION_USER_PRESENT && action != Intent.ACTION_BOOT_COMPLETED) return
        if (action == Intent.ACTION_BOOT_COMPLETED) {
            com.credixcel.control.device.FactoryResetAuthorization.enforceAtBoot(context)
        }
''',
    "boot-time factory reset fail-closed enforcement"
)

print("PASS: signed 30-minute factory-reset authorization, expiry worker, boot fail-closed guard, and financial-UNLOCK separation applied.")
