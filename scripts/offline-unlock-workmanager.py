from pathlib import Path
import sys

root = Path(sys.argv[1])
src = root / "android/app/src/main/java/com/credixcel/control"
main = src / "MainActivity.kt"
text = main.read_text(encoding="utf-8")

old = """    private fun syncPendingOfflineUnlock() {
        if(!::prefs.isInitialized || !prefs.manualUnlockPendingSync || prefs.pendingOfflineUnlockToken.isNullOrBlank()) return
        lifecycleScope.launch(Dispatchers.IO) {
            val did=prefs.deviceId ?: return@launch; val dt=prefs.token ?: return@launch
            val aid=Settings.Secure.getString(contentResolver,Settings.Secure.ANDROID_ID) ?: "unknown"
            runCatching { buildApi(prefs.serverUrl).redeemOfflineUnlock(com.credixcel.control.network.OfflineUnlockRedeemRequest(did,dt,prefs.pendingOfflineUnlockToken!!,aid)) }
                .onSuccess { r -> if(r.accepted) { prefs.lastDeviceStatus=r.deviceStatus; prefs.lastContractStatus=if(r.contractActive) "ACTIVE" else "REVIEW_REQUIRED"; prefs.pendingOfflineUnlockToken=null; prefs.manualUnlockPendingSync=false } }
                .onFailure { Log.w("CREDIXCEL-OFFLINE-UNLOCK","Sync pending: "+it.message) }
        }
    }
"""
new = """    private fun syncPendingOfflineUnlock() {
        if (!::prefs.isInitialized || !prefs.manualUnlockPendingSync ||
            prefs.pendingOfflineUnlockToken.isNullOrBlank()) return
        OfflineUnlockSync.enqueue(this)
    }
"""
if old not in text:
    raise SystemExit("No se encontró la función de sincronización original esperada.")
if "OfflineUnlockSync.enqueue(this)" not in text:
    text = text.replace(old, new, 1)
if "import com.credixcel.control.OfflineUnlockSync" not in text:
    text = text.replace("import com.credixcel.control.data.Prefs\n",
                        "import com.credixcel.control.data.Prefs\nimport com.credixcel.control.OfflineUnlockSync\n", 1)
main.write_text(text, encoding="utf-8")

worker = src / "OfflineUnlockSync.kt"
worker.write_text(r'''package com.credixcel.control

import android.content.Context
import android.provider.Settings
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.credixcel.control.data.Prefs
import com.credixcel.control.network.CredixcelApi
import com.credixcel.control.network.OfflineUnlockRedeemRequest
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory
import java.net.URL
import java.util.concurrent.TimeUnit

private const val TAG = "CREDIXCEL-OFFLINE-UNLOCK"
private const val UNIQUE_WORK = "credixcel_offline_unlock_sync"

class OfflineUnlockSyncWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result {
        val prefs = Prefs(applicationContext)
        if (!prefs.manualUnlockPendingSync) return Result.success()

        val pending = prefs.pendingOfflineUnlockToken
        val deviceId = prefs.deviceId
        val deviceToken = prefs.token
        if (pending.isNullOrBlank() || deviceId.isNullOrBlank() || deviceToken.isNullOrBlank()) {
            Log.w(TAG, "Faltan datos persistidos; WorkManager volverá a intentar.")
            return Result.retry()
        }

        return try {
            val androidId = Settings.Secure.getString(
                applicationContext.contentResolver, Settings.Secure.ANDROID_ID
            ) ?: return Result.failure()
            val response = buildApi(prefs.serverUrl).redeemOfflineUnlock(
                OfflineUnlockRedeemRequest(deviceId, deviceToken, pending, androidId)
            )
            if (!response.accepted) {
                Log.e(TAG, "El servidor rechazó la autorización pendiente: ${response.message ?: "sin detalle"}")
                // Preserve the local pending marker/token for an administrator's review.
                return Result.failure(
                    Data.Builder().putString("reason", response.message ?: "REJECTED").build()
                )
            }

            prefs.lastDeviceStatus = response.deviceStatus
            prefs.lastContractStatus = if (response.contractActive) "ACTIVE" else "REVIEW_REQUIRED"
            prefs.pendingOfflineUnlockToken = null
            prefs.manualUnlockPendingSync = false
            Log.i(TAG, "Autorización offline sincronizada; contractActive=${response.contractActive}")
            Result.success()
        } catch (error: Exception) {
            Log.w(TAG, "Fallo transitorio; se reintentará con conexión: ${error.message}")
            Result.retry()
        }
    }

    private fun buildApi(rawUrl: String): CredixcelApi {
        val normalized = rawUrl.trim().trimEnd('/')
        require(normalized.startsWith("https://", ignoreCase = true)) {
            "El servidor debe usar HTTPS"
        }
        val parsed = URL(normalized)
        require(parsed.host.isNotBlank()) { "La dirección del servidor no es válida" }
        val json = Json { ignoreUnknownKeys = true }
        return Retrofit.Builder()
            .baseUrl("$normalized/")
            .client(OkHttpClient.Builder().build())
            .addConverterFactory(json.asConverterFactory("application/json".toMediaType()))
            .build()
            .create(CredixcelApi::class.java)
    }
}

object OfflineUnlockSync {
    fun enqueue(context: Context) {
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()
        val request = OneTimeWorkRequestBuilder<OfflineUnlockSyncWorker>()
            .setConstraints(constraints)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context.applicationContext).enqueueUniqueWork(
            UNIQUE_WORK, ExistingWorkPolicy.KEEP, request
        )
    }
}
''', encoding="utf-8")

gradle = root / "android/app/build.gradle.kts"
g = gradle.read_text(encoding="utf-8")
if 'versionCode = 68' in g and 'versionName = "1.4.11-offline-unlock-r1"' in g:
    g = g.replace("versionCode = 68", "versionCode = 70", 1)
    g = g.replace('versionName = "1.4.11-offline-unlock-r1"', 'versionName = "1.4.11-offline-unlock-r3"', 1)
elif not ('versionCode = 70' in g and 'versionName = "1.4.11-offline-unlock-r3"' in g):
    raise SystemExit("Versión base inesperada; se cancela el parche.")
gradle.write_text(g, encoding="utf-8")
print("PASS: Worker persistente, red CONNECTED, trabajo único, reintento exponencial; versión 70/r3")
