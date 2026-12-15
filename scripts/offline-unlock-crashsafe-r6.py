from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"
main_path = base / "MainActivity.kt"
prefs_path = base / "data/Prefs.kt"

main = main_path.read_text(encoding="utf-8")
prefs = prefs_path.read_text(encoding="utf-8")

# Offline authorization is intentionally usable after the device has been offline
# for days. Keep the future-issuedAt bound and trusted clock, but do not impose
# the separate 30-minute reset-authorization window on this token.
expiry = '        require(now-issued<=30L*60L*1000L) { "La autorización venció; solicita una nueva al administrador." }\n'
if expiry in main:
    main = main.replace(expiry, "", 1)
elif "now-issued<=30L*60L*1000L" in main:
    raise SystemExit("Se encontró una variante inesperada del límite de 30 minutos.")
if "now-issued<=30L*60L*1000L" in main:
    raise SystemExit("El verificador Android todavía limita la autorización offline a 30 minutos.")

# Replace consume-before-unlock with a retryable pending state. The JTI is only
# committed after Android confirms the local release. A failed or interrupted
# attempt retains the exact token so only that same authorization can be retried.
old_start = '''        val authorization = verifyOfflineAuthorization(raw)
        if (!prefs.consumeOfflineUnlockId(authorization.optString("jti"))) {
            return "Esta autorización ya fue utilizada o el registro local no está disponible. Solicita una nueva."
        }
        prefs.pendingOfflineUnlockToken=raw; prefs.manualUnlockPendingSync=true; prefs.protectionActive=false
'''
new_start = '''        val authorization = verifyOfflineAuthorization(raw)
        val jti = authorization.optString("jti")
        if (prefs.isOfflineUnlockIdConsumed(jti)) {
            return "Esta autorización ya fue utilizada. Solicita una nueva al administrador."
        }
        if (prefs.manualUnlockPendingSync) {
            if (prefs.pendingOfflineUnlockToken == raw) {
                syncPendingOfflineUnlock()
                return "Esta autorización ya desbloqueó el equipo; la sincronización sigue pendiente."
            }
            return "Hay otra autorización pendiente de sincronización. No se aceptará una distinta."
        }
        val existingPending = prefs.pendingOfflineUnlockToken
        if (!existingPending.isNullOrBlank() && existingPending != raw) {
            return "Existe un intento anterior pendiente. Debes reutilizar esa misma autorización."
        }
        // Persist token first; keep protection active until Android confirms unlock.
        prefs.pendingOfflineUnlockToken = raw
        prefs.offlineUnlockInProgress = true
'''
if old_start not in main:
    raise SystemExit("No se encontró el bloque exacto de consumo JTI previo al desbloqueo.")
main = main.replace(old_start, new_start, 1)

# On all failure paths, restore protection but retain the pending token for retry.
old_failure = 'prefs.protectionActive=true; prefs.manualUnlockPendingSync=false; prefs.pendingOfflineUnlockToken=null'
count = main.count(old_failure)
if count < 2:
    raise SystemExit(f"Se esperaban al menos dos rutas de fallo; encontradas {count}.")
main = main.replace(old_failure, 'prefs.protectionActive=true; prefs.offlineUnlockInProgress=false', count)

# After Android has confirmed Lock Task is stopped, atomically persist the one-time
# JTI and the server-sync-pending state before reporting success.
success_anchor = '''            lockScreenVisible=false; lockPendingVisible=false; connectivityScreenVisible=false
            syncPendingOfflineUnlock()
'''
success_replacement = '''            if (!prefs.completeOfflineUnlock(jti, raw)) {
                DeviceActions.configureKiosk(this)
                DeviceActions.applyFinancingProtection(this)
                prefs.protectionActive=true
                prefs.offlineUnlockInProgress=false
                return "Android desbloqueó, pero no se pudo guardar la autorización de forma segura; se restauró la protección."
            }
            lockScreenVisible=false; lockPendingVisible=false; connectivityScreenVisible=false
            syncPendingOfflineUnlock()
'''
if success_anchor not in main:
    raise SystemExit("No se encontró el punto de confirmación de desbloqueo para registrar el JTI.")
main = main.replace(success_anchor, success_replacement, 1)

# Reuse the retained authorization in the input after an app/process restart.
main = main.replace(
    'var offlineAuthorization by remember { mutableStateOf("") }',
    'var offlineAuthorization by remember { mutableStateOf(prefs.pendingOfflineUnlockToken ?: "") }',
    1
)

# Add a crash-safe state and atomic completion method to Prefs. The credential
# store commit is the source of truth; device-protected state is mirrored so boot
# recovery remains fail-closed and the replay check survives reboot.
if "fun completeOfflineUnlock" not in prefs:
    anchor = '''    var deviceId: String?
'''
    methods = r'''    var offlineUnlockInProgress: Boolean
        get() = p.getBoolean("offline_unlock_in_progress", false)
        set(value) {
            p.edit().putBoolean("offline_unlock_in_progress", value).commit()
            bootState.edit().putBoolean("offline_unlock_in_progress", value).commit()
        }

    @Synchronized
    fun isOfflineUnlockIdConsumed(jti: String): Boolean {
        if (jti.isBlank() || jti.length > 160) return true
        val protectedSeen = bootState.getStringSet("consumed_offline_unlock_jtis", emptySet()) ?: emptySet()
        val credentialSeen = p.getStringSet("consumed_offline_unlock_jtis", emptySet()) ?: emptySet()
        return jti in protectedSeen || jti in credentialSeen
    }

    /**
     * Commits the JTI only after local Android unlock has been confirmed.
     * The same transaction stores the exact token for idempotent server sync.
     */
    @Synchronized
    fun completeOfflineUnlock(jti: String, rawToken: String): Boolean {
        if (jti.isBlank() || jti.length > 160 || rawToken.isBlank() || rawToken.length > 4096) return false
        val protectedSeen = (bootState.getStringSet("consumed_offline_unlock_jtis", emptySet()) ?: emptySet()).toMutableSet()
        val credentialSeen = (p.getStringSet("consumed_offline_unlock_jtis", emptySet()) ?: emptySet()).toMutableSet()
        if (jti in protectedSeen || jti in credentialSeen) return false
        if (protectedSeen.size >= 500 || credentialSeen.size >= 500) return false
        protectedSeen.add(jti)
        credentialSeen.add(jti)

        // One credential-protected commit atomically records consumption and sync work.
        val saved = p.edit()
            .putStringSet("consumed_offline_unlock_jtis", credentialSeen)
            .putString("pending_offline_unlock_token", rawToken)
            .putBoolean("manual_unlock_pending_sync", true)
            .putBoolean("offline_unlock_in_progress", false)
            .putBoolean("protection_active", false)
            .commit()
        if (!saved) return false

        // Mirror to device-protected storage. If this mirror fails, the credential
        // record still prevents replay and the app can retry synchronization.
        bootState.edit()
            .putStringSet("consumed_offline_unlock_jtis", protectedSeen)
            .putString("pending_offline_unlock_token", rawToken)
            .putBoolean("manual_unlock_pending_sync", true)
            .putBoolean("offline_unlock_in_progress", false)
            .putBoolean("protection_active", false)
            .commit()
        return true
    }

'''
    if anchor not in prefs:
        raise SystemExit("No se encontró el ancla Prefs.deviceId.")
    prefs = prefs.replace(anchor, methods + anchor, 1)

# Ensure we have not left the old eager-consumption call in generated Kotlin.
if "consumeOfflineUnlockId(" in main or "consumeOfflineUnlockId(" in prefs:
    raise SystemExit("La ruta antigua de consumo anticipado de JTI sigue presente.")
if "completeOfflineUnlock(jti, raw)" not in main:
    raise SystemExit("No se instaló el commit final del JTI.")
if "offlineUnlockInProgress" not in prefs:
    raise SystemExit("No se instaló el estado persistente de intento offline.")

main_path.write_text(main, encoding="utf-8")
prefs_path.write_text(prefs, encoding="utf-8")

gradle = root / "android/app/build.gradle.kts"
g = gradle.read_text(encoding="utf-8")
g, c1 = re.subn(r'(?m)^(\s*versionCode\s*=\s*)72\s*$', r'\g<1>73', g, count=1)
g, c2 = re.subn(
    r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r5-prodkey"\s*$',
    r'\g<1>"1.4.11-offline-unlock-r6-crashsafe"',
    g,
    count=1
)
if c1 != 1 or c2 != 1:
    raise SystemExit(f"Versión base inesperada: versionCode={c1}, versionName={c2}")
gradle.write_text(g, encoding="utf-8")

print("PASS: offline authorization has no 30-minute expiry.")
print("PASS: JTI is committed only after confirmed local unlock.")
print("PASS: failed/crashed attempts retain the same retryable authorization.")
print("PASS: exact pending token is required; different token is rejected.")
print("PASS: versionCode=73 versionName=1.4.11-offline-unlock-r6-crashsafe")
