#!/usr/bin/env python3
"""Integrate device-bound six-digit offline unlock into the generated r7 Android source."""
from pathlib import Path
import re
import sys

if len(sys.argv) != 2:
    raise SystemExit("usage: offline-unlock-six-digit-android.py PROJECT_DIR")

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"
main_path = base / "MainActivity.kt"
prefs_path = base / "data/Prefs.kt"
api_path = base / "network/Api.kt"
gradle_path = root / "android/app/build.gradle.kts"
for path in (main_path, prefs_path, api_path, gradle_path):
    if not path.is_file():
        raise SystemExit(f"Missing required Android source file: {path}")

def replace_once(source: str, old: str, new: str, label: str) -> str:
    count = source.count(old)
    if count != 1:
        raise SystemExit(f"{label}: expected one anchor, found {count}")
    return source.replace(old, new, 1)

main = main_path.read_text(encoding="utf-8")
prefs = prefs_path.read_text(encoding="utf-8")
api = api_path.read_text(encoding="utf-8")
gradle = gradle_path.read_text(encoding="utf-8")

# Network DTOs and endpoint. The signed JWT remains internal to the app.
api_anchor = """@Serializable
data class OfflineUnlockRedeemResponse(val accepted:Boolean,val idempotent:Boolean=false,val contractActive:Boolean=false,val deviceStatus:String,val message:String?=null)
"""
api_addition = api_anchor + """
@Serializable
data class OfflineUnlockPendingRequest(
    val deviceId: String,
    val deviceToken: String,
    val androidId: String
)

@Serializable
data class OfflineUnlockPendingResponse(
    val available: Boolean = false,
    val token: String? = null,
    val pin: String? = null,
    val tokenId: String? = null,
    val lockCommandId: String? = null
)
"""
api = replace_once(api, api_anchor, api_addition, "offline unlock response DTO")
api_endpoint_anchor = '    @POST("/api/device/offline-unlock/redeem")\n'
api_endpoint = """    @POST("/api/device/offline-unlock/pending")
    suspend fun fetchPendingOfflineUnlock(@Body body: OfflineUnlockPendingRequest): OfflineUnlockPendingResponse

"""
api = replace_once(api, api_endpoint_anchor, api_endpoint + api_endpoint_anchor, "offline unlock API endpoint")

# Persist the PIN/token pair in app-private credential storage. Attempt counters and
# lockout deadline are mirrored only in device-protected storage so reboot does not reset them.
prefs_anchor = "    var deviceId: String?\n"
prefs_addition = """    var offlineUnlockToken: String?
        get() = p.getString("offline_unlock_token", null)
        set(value) {
            if (value.isNullOrBlank()) p.edit().remove("offline_unlock_token").commit()
            else p.edit().putString("offline_unlock_token", value).commit()
        }

    var offlineUnlockPin: String?
        get() = p.getString("offline_unlock_pin", null)
        private set(value) {
            if (value.isNullOrBlank()) p.edit().remove("offline_unlock_pin").commit()
            else p.edit().putString("offline_unlock_pin", value).commit()
        }

    var offlineUnlockTokenId: String?
        get() = p.getString("offline_unlock_token_id", null)
        private set(value) {
            if (value.isNullOrBlank()) p.edit().remove("offline_unlock_token_id").commit()
            else p.edit().putString("offline_unlock_token_id", value).commit()
        }

    var offlineUnlockLockCommandId: String?
        get() = p.getString("offline_unlock_lock_command_id", null)
        private set(value) {
            if (value.isNullOrBlank()) p.edit().remove("offline_unlock_lock_command_id").commit()
            else p.edit().putString("offline_unlock_lock_command_id", value).commit()
        }

    @Synchronized
    fun saveOfflineUnlockAuthorization(rawToken: String, pin: String, tokenId: String, lockCommandId: String): Boolean {
        if (rawToken.length !in 20..4096 || !pin.matches(Regex("\\\\d{6}")) ||
            tokenId.isBlank() || lockCommandId.isBlank() || manualUnlockPendingSync) return false
        return p.edit()
            .putString("offline_unlock_token", rawToken)
            .putString("offline_unlock_pin", pin)
            .putString("offline_unlock_token_id", tokenId)
            .putString("offline_unlock_lock_command_id", lockCommandId)
            .commit()
    }

    @Synchronized
    fun clearOfflineUnlockAuthorization(): Boolean {
        return p.edit()
            .remove("offline_unlock_token")
            .remove("offline_unlock_pin")
            .remove("offline_unlock_token_id")
            .remove("offline_unlock_lock_command_id")
            .commit()
    }

    @Synchronized
    fun offlinePinLockedUntil(): Long =
        bootState.getLong("offline_pin_locked_until_ms", 0L)

    @Synchronized
    fun recordOfflinePinFailure(now: Long): Long {
        val currentLock = offlinePinLockedUntil()
        if (now < currentLock) return currentLock
        val attempts = bootState.getInt("offline_pin_failed_attempts", 0) + 1
        if (attempts >= 5) {
            val until = now + 15L * 60L * 1000L
            val saved = bootState.edit()
                .putInt("offline_pin_failed_attempts", 0)
                .putLong("offline_pin_locked_until_ms", until)
                .commit()
            if (!saved) throw IllegalStateException("No se pudo guardar el bloqueo temporal de PIN.")
            return until
        }
        if (!bootState.edit().putInt("offline_pin_failed_attempts", attempts).commit()) {
            throw IllegalStateException("No se pudo guardar el intento de PIN.")
        }
        return 0L
    }

    @Synchronized
    fun clearOfflinePinFailures() {
        if (!bootState.edit()
            .putInt("offline_pin_failed_attempts", 0)
            .putLong("offline_pin_locked_until_ms", 0L)
            .commit()) {
            throw IllegalStateException("No se pudo restablecer el contador de PIN.")
        }
    }

"""
prefs = replace_once(prefs, prefs_anchor, prefs_addition + prefs_anchor, "Prefs.deviceId insertion")

# Remove the cached PIN/token pair in the same durable commit that consumes the JTI.
complete_anchor = """        val saved = p.edit()
            .putStringSet("consumed_offline_unlock_jtis", credentialSeen)
            .putString("pending_offline_unlock_token", rawToken)
            .putBoolean("manual_unlock_pending_sync", true)
            .putBoolean("offline_unlock_in_progress", false)
            .putBoolean("protection_active", false)
            .commit()
"""
complete_replacement = """        val saved = p.edit()
            .putStringSet("consumed_offline_unlock_jtis", credentialSeen)
            .putString("pending_offline_unlock_token", rawToken)
            .putBoolean("manual_unlock_pending_sync", true)
            .putBoolean("offline_unlock_in_progress", false)
            .putBoolean("protection_active", false)
            .remove("offline_unlock_token")
            .remove("offline_unlock_pin")
            .remove("offline_unlock_token_id")
            .remove("offline_unlock_lock_command_id")
            .commit()
"""
prefs = replace_once(prefs, complete_anchor, complete_replacement, "atomic offline unlock completion")

# Compose numeric keypad and state.
main = replace_once(
    main,
    "import androidx.compose.foundation.layout.padding\n",
    "import androidx.compose.foundation.layout.padding\nimport androidx.compose.foundation.text.KeyboardOptions\n",
    "Compose keyboard import"
)
main = replace_once(
    main,
    "import androidx.compose.ui.unit.dp\n",
    "import androidx.compose.ui.unit.dp\nimport androidx.compose.ui.text.input.KeyboardType\n",
    "numeric keyboard type import"
)
main = replace_once(
    main,
    "import java.security.KeyFactory\n",
    "import java.security.KeyFactory\nimport java.security.MessageDigest\n",
    "constant-time PIN comparison import"
)
main = replace_once(
    main,
    "    private var offlineUnlockSyncInProgress = false\n",
    "    private var offlineUnlockSyncInProgress = false\n    private var offlineUnlockPrefetchInProgress = false\n    private var offlinePinAvailable by mutableStateOf(false)\n    private var offlinePinStatus by mutableStateOf(\"Todavía no se ha preparado el PIN.\")\n",
    "offline PIN activity state"
)
main = replace_once(
    main,
    "        prefs = Prefs(this)\n",
    "        prefs = Prefs(this)\n        offlinePinAvailable = !prefs.offlineUnlockPin.isNullOrBlank() && !prefs.offlineUnlockToken.isNullOrBlank()\n",
    "initialize offline PIN availability"
)
main = replace_once(
    main,
    """        override fun onAvailable(network: Network) {
            if (::prefs.isInitialized && prefs.manualUnlockPendingSync) syncPendingOfflineUnlock()
        }
""",
    """        override fun onAvailable(network: Network) {
            if (::prefs.isInitialized) {
                if (prefs.manualUnlockPendingSync) syncPendingOfflineUnlock()
                else if (prefs.protectionActive) prefetchOfflineUnlockAuthorization()
            }
        }
""",
    "network callback prefetch"
)
main = replace_once(
    main,
    "        if (::prefs.isInitialized && prefs.manualUnlockPendingSync) syncPendingOfflineUnlock()\n",
    "        if (::prefs.isInitialized && prefs.manualUnlockPendingSync) syncPendingOfflineUnlock()\n        else if (::prefs.isInitialized && prefs.protectionActive) prefetchOfflineUnlockAuthorization()\n",
    "onStart offline PIN prefetch"
)
main = replace_once(
    main,
    "        } else if (prefs.protectionActive && !releaseInProgress) {\n            enterManagedLockTask()\n",
    "        } else if (prefs.protectionActive && !releaseInProgress) {\n            prefetchOfflineUnlockAuthorization()\n            enterManagedLockTask()\n",
    "onResume offline PIN prefetch"
)
main = replace_once(
    main,
    """                if (acknowledged) {
                    prefs.clearPendingCommand()
                    if (action == "UNLOCK_DEVICE" && success) {
                        returnToSystemHome()
                    }
                }
""",
    """                if (acknowledged) {
                    prefs.clearPendingCommand()
                    if (action == "LOCK_DEVICE" && success) prefetchOfflineUnlockAuthorization()
                    if (action == "UNLOCK_DEVICE" && success) {
                        prefs.clearOfflineUnlockAuthorization()
                        offlinePinAvailable = false
                        returnToSystemHome()
                    }
                }
""",
    "command ACK PIN lifecycle"
)

# Replace the full-token text area with a six-digit numeric PIN field.
old_ui = """                    var offlineAuthorization by remember { mutableStateOf(prefs.pendingOfflineUnlockToken ?: "") }
                    var offlineUnlockMessage by remember { mutableStateOf("") }
                    OutlinedTextField(value=offlineAuthorization,onValueChange={offlineAuthorization=it},label={Text("Autorización firmada para este equipo")},supportingText={Text("Pega el texto completo del panel. Funciona sin internet.")},modifier=Modifier.fillMaxWidth().padding(top=18.dp),minLines=3)
                    Button(onClick={ lifecycleScope.launch { offlineUnlockMessage=runCatching { releaseWithOfflineAuthorization(offlineAuthorization.trim()) }.getOrElse { "Error: "+(it.message ?: "validación fallida") } } },enabled=offlineAuthorization.isNotBlank(),modifier=Modifier.fillMaxWidth().padding(top=8.dp)){Text("Desbloquear sin conexión")}
                    if(offlineUnlockMessage.isNotBlank()) Text(offlineUnlockMessage,modifier=Modifier.padding(top=8.dp))
"""
new_ui = """                    var offlinePin by remember { mutableStateOf("") }
                    var offlineUnlockMessage by remember { mutableStateOf("") }
                    if (offlinePinAvailable) {
                        Text("PIN de liberación sin conexión", modifier = Modifier.padding(top = 18.dp))
                        OutlinedTextField(
                            value = offlinePin,
                            onValueChange = { offlinePin = it.filter(Char::isDigit).take(6) },
                            label = { Text("Introduce los seis dígitos") },
                            supportingText = { Text("El PIN fue preparado para este equipo y el último bloqueo confirmado.") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                            modifier = Modifier.fillMaxWidth().padding(top = 8.dp)
                        )
                        Button(
                            onClick = {
                                lifecycleScope.launch {
                                    offlineUnlockMessage = runCatching { releaseWithOfflinePin(offlinePin) }
                                        .getOrElse { "No se pudo validar el PIN: " + (it.message ?: "error de validación") }
                                }
                            },
                            enabled = offlinePin.length == 6,
                            modifier = Modifier.fillMaxWidth().padding(top = 8.dp)
                        ) { Text("Desbloquear sin conexión") }
                    } else {
                        Text(offlinePinStatus, modifier = Modifier.padding(top = 18.dp))
                        Button(
                            onClick = { prefetchOfflineUnlockAuthorization() },
                            enabled = !offlineUnlockPrefetchInProgress,
                            modifier = Modifier.fillMaxWidth().padding(top = 8.dp)
                        ) {
                            Text(if (offlineUnlockPrefetchInProgress) "Preparando PIN..." else "Reintentar preparar PIN")
                        }
                    }
                    if (offlineUnlockMessage.isNotBlank()) Text(offlineUnlockMessage, modifier = Modifier.padding(top = 8.dp))
"""
main = replace_once(main, old_ui, new_ui, "six digit offline lock screen UI")

# Prefetch the signed authorization only while protected and online. 404/403/409
# invalidates a stale cached PIN; transient network errors preserve it for offline use.
helper_anchor = "    private fun syncPendingOfflineUnlock() {\n"
helpers = """    private fun prefetchOfflineUnlockAuthorization() {
        if (!::prefs.isInitialized || !prefs.protectionActive ||
            prefs.manualUnlockPendingSync || offlineUnlockPrefetchInProgress) return
        val deviceId = prefs.deviceId ?: return
        val deviceToken = prefs.token ?: return
        val androidId = Settings.Secure.getString(contentResolver, Settings.Secure.ANDROID_ID) ?: return
        offlineUnlockPrefetchInProgress = true
        offlinePinStatus = "Conectando con CREDIXCEL para recuperar la autorización de este bloqueo..."
        lifecycleScope.launch {
            try {
                val response = withContext(Dispatchers.IO) {
                    buildApi(prefs.serverUrl).fetchPendingOfflineUnlock(
                        com.credixcel.control.network.OfflineUnlockPendingRequest(deviceId, deviceToken, androidId)
                    )
                }
                if (!response.available) {
                    prefs.clearOfflineUnlockAuthorization()
                    offlinePinAvailable = false
                    offlinePinStatus = "El servidor todavía no ofrece un PIN válido para este bloqueo. Comprueba la conexión y vuelve a intentarlo."
                    return@launch
                }
                val rawToken = response.token ?: error("El servidor no entregó la autorización firmada.")
                val pin = response.pin ?: error("El servidor no entregó el PIN.")
                val tokenId = response.tokenId ?: error("Falta el identificador de autorización.")
                val lockCommandId = response.lockCommandId ?: error("Falta el identificador del bloqueo.")
                require(pin.matches(Regex("\\\\d{6}"))) { "El PIN recibido no tiene seis dígitos." }
                val payload = verifyOfflineAuthorization(rawToken)
                require(payload.optString("jti") == tokenId) { "El PIN no corresponde al identificador firmado." }
                require(payload.optString("lockCommandId") == lockCommandId) { "La autorización no corresponde al último bloqueo." }
                require(prefs.saveOfflineUnlockAuthorization(rawToken, pin, tokenId, lockCommandId)) {
                    "No se pudo guardar la autorización offline."
                }
                offlinePinAvailable = true
                offlinePinStatus = "PIN de seis dígitos listo para este equipo."
                Log.i("CREDIXCEL-OFFLINE-UNLOCK", "Autorización y PIN de seis dígitos guardados para el bloqueo confirmado.")
            } catch (error: HttpException) {
                if (error.code() == 404 || error.code() == 403 || error.code() == 409) {
                    prefs.clearOfflineUnlockAuthorization()
                    offlinePinAvailable = false
                    offlinePinStatus = "La autorización ya no corresponde al bloqueo vigente. Solicita que se confirme un bloqueo válido y vuelve a intentar."
                } else {
                    offlinePinStatus = "No se pudo conectar para preparar el PIN. Revisa internet y pulsa Reintentar preparar PIN."
                    Log.w("CREDIXCEL-OFFLINE-UNLOCK", "No se pudo actualizar el PIN; se conserva la autorización local existente.", error)
                }
            } catch (error: Exception) {
                offlinePinStatus = "No se pudo preparar el PIN: " + (error.message ?: "error de conexión").take(180) + ". Pulsa Reintentar preparar PIN."
                Log.w("CREDIXCEL-OFFLINE-UNLOCK", "No se pudo preparar el PIN offline.", error)
            } finally {
                offlineUnlockPrefetchInProgress = false
            }
        }
    }

    private suspend fun releaseWithOfflinePin(enteredPin: String): String {
        val bootCount = runCatching {
            android.provider.Settings.Global.getInt(contentResolver, android.provider.Settings.Global.BOOT_COUNT)
        }.getOrDefault(-1)
        val trustedNow = prefs.trustedOfflineNow(
            System.currentTimeMillis(), android.os.SystemClock.elapsedRealtime(), bootCount
        )
        val lockedUntil = prefs.offlinePinLockedUntil()
        if (trustedNow < lockedUntil) {
            val minutes = ((lockedUntil - trustedNow + 59999L) / 60000L).coerceAtLeast(1L)
            return "Demasiados intentos. Espera aproximadamente $minutes minuto(s) antes de volver a intentarlo."
        }
        if (!enteredPin.matches(Regex("\\\\d{6}"))) return "Introduce los seis dígitos del PIN."
        val expectedPin = prefs.offlineUnlockPin ?: return "No hay un PIN offline guardado para este bloqueo."
        val rawToken = prefs.offlineUnlockToken ?: return "No hay una autorización firmada guardada para este PIN."
        val matches = MessageDigest.isEqual(
            enteredPin.toByteArray(Charsets.UTF_8),
            expectedPin.toByteArray(Charsets.UTF_8)
        )
        if (!matches) {
            val lockout = prefs.recordOfflinePinFailure(trustedNow)
            return if (lockout > trustedNow) {
                "PIN incorrecto. Se alcanzó el límite de cinco intentos; espera 15 minutos."
            } else {
                "PIN incorrecto. Intento registrado; después de cinco intentos se bloqueará temporalmente."
            }
        }
        val payload = verifyOfflineAuthorization(rawToken)
        require(payload.optString("jti") == prefs.offlineUnlockTokenId) {
            "El PIN no coincide con la autorización guardada."
        }
        require(payload.optString("lockCommandId") == prefs.offlineUnlockLockCommandId) {
            "La autorización pertenece a otro bloqueo."
        }
        prefs.clearOfflinePinFailures()
        return releaseWithOfflineAuthorization(rawToken)
    }

"""
main = replace_once(main, helper_anchor, helpers + helper_anchor, "offline PIN helper insertion")
main = replace_once(
    main,
    """            if (!prefs.completeOfflineUnlock(jti, raw)) {
                DeviceActions.configureKiosk(this)
                DeviceActions.applyFinancingProtection(this)
                prefs.protectionActive=true
                prefs.offlineUnlockInProgress=false
                return "Android desbloqueó, pero no se pudo guardar la autorización de forma segura; se restauró la protección."
            }
            lockScreenVisible=false; lockPendingVisible=false; connectivityScreenVisible=false
""",
    """            if (!prefs.completeOfflineUnlock(jti, raw)) {
                DeviceActions.configureKiosk(this)
                DeviceActions.applyFinancingProtection(this)
                prefs.protectionActive=true
                prefs.offlineUnlockInProgress=false
                return "Android desbloqueó, pero no se pudo guardar la autorización de forma segura; se restauró la protección."
            }
            offlinePinAvailable = false
            lockScreenVisible=false; lockPendingVisible=false; connectivityScreenVisible=false
""",
    "clear PIN availability after successful local release"
)

# Version increment from the exact r7 artifact source.
gradle_lines = gradle.splitlines()
code = [i for i, line in enumerate(gradle_lines) if line.strip() == "versionCode = 74"]
name = [i for i, line in enumerate(gradle_lines) if line.strip() == 'versionName = "1.4.11-offline-unlock-r7-atomic-sync"']
if len(code) != 1 or len(name) != 1:
    raise SystemExit(f"Unexpected base version: versionCode matches={len(code)}, versionName matches={len(name)}")
gradle_lines[code[0]] = "        versionCode = 75"
gradle_lines[name[0]] = '        versionName = "1.4.11-offline-unlock-r8-six-digit"'
gradle = "\n".join(gradle_lines) + "\n"

# Fail closed on incomplete or duplicate patching before writing anything.
checks = {
    "six digit API request": "fetchPendingOfflineUnlock" in api,
    "PIN field": 'Text("Introduce los seis dígitos")' in main,
    "local PIN validation": "releaseWithOfflinePin" in main,
    "attempt limit": "recordOfflinePinFailure" in main and "offline_pin_failed_attempts" in prefs,
    "persistent lockout": "offline_pin_locked_until_ms" in prefs,
    "JWT signature verifier retained": "SHA256withRSA" in main and "verifier.verify(sigBytes)" in main,
    "atomic r7 sync retained": "finishOfflineUnlockSync" in (base / "OfflineUnlockSync.kt").read_text(encoding="utf-8"),
    "version 75": "versionCode = 75" in gradle and "1.4.11-offline-unlock-r8-six-digit" in gradle,
}
failed = [name for name, ok in checks.items() if not ok]
if failed:
    raise SystemExit("Post-patch checks failed: " + ", ".join(failed))

api_path.write_text(api, encoding="utf-8")
prefs_path.write_text(prefs, encoding="utf-8")
main_path.write_text(main, encoding="utf-8")
gradle_path.write_text(gradle, encoding="utf-8")
print("PASS: six-digit numeric PIN replaces manual JWT entry.")
print("PASS: app fetches and validates the signed authorization after a confirmed lock.")
print("PASS: PIN is device/token scoped; RSA signature, Android ID, JTI and lock-command checks remain.")
print("PASS: five failed attempts trigger a persistent 15-minute lockout.")
print("PASS: cached PIN/token are removed atomically when the offline unlock is consumed.")
print("PASS: r7 atomic WorkManager synchronization is preserved.")
print("PASS: versionCode=75 versionName=1.4.11-offline-unlock-r8-six-digit")

# Recovery r10: expose a retry action and retain clear UI diagnostics when PIN prefetch fails.

# r10 recovery release uses versionCode 77 to install as an update over r9.
