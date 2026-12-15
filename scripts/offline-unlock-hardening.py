from pathlib import Path
import sys

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"
prefs_path = base / "data/Prefs.kt"
main_path = base / "MainActivity.kt"

prefs = prefs_path.read_text(encoding="utf-8")
if "fun consumeOfflineUnlockId" not in prefs:
    anchor = """    var deviceId: String?
"""
    addition = r'''    /**
     * Durable local replay guard. Writes the jti to device-protected storage first,
     * then credential-encrypted storage. Never evicts old IDs: fail closed at capacity.
     */
    @Synchronized
    fun consumeOfflineUnlockId(jti: String): Boolean {
        if (jti.isBlank() || jti.length > 160) return false
        val protectedSeen = (bootState.getStringSet("consumed_offline_unlock_jtis", emptySet()) ?: emptySet()).toMutableSet()
        val credentialSeen = (p.getStringSet("consumed_offline_unlock_jtis", emptySet()) ?: emptySet()).toMutableSet()
        if (jti in protectedSeen || jti in credentialSeen) return false
        if (protectedSeen.size >= 500 || credentialSeen.size >= 500) return false
        protectedSeen.add(jti)
        credentialSeen.add(jti)
        if (!bootState.edit().putStringSet("consumed_offline_unlock_jtis", protectedSeen).commit()) return false
        return p.edit().putStringSet("consumed_offline_unlock_jtis", credentialSeen).commit()
    }

    /**
     * Prevents wall-clock rollback after the first local validation, including across
     * process restarts. Across reboot, a clock earlier than the last persisted high-water
     * mark fails closed. A first-use clock cannot be made cryptographically trusted offline.
     */
    @Synchronized
    fun trustedOfflineNow(wallNow: Long, elapsedNow: Long, bootCount: Int): Long {
        val previousWall = bootState.getLong("offline_clock_wall_ms", 0L)
        val previousElapsed = bootState.getLong("offline_clock_elapsed_ms", -1L)
        val previousBoot = bootState.getInt("offline_clock_boot_count", -1)
        val effectiveNow = if (previousWall > 0L && previousBoot == bootCount &&
            previousElapsed >= 0L && elapsedNow >= previousElapsed) {
            maxOf(wallNow, previousWall + (elapsedNow - previousElapsed))
        } else {
            if (previousWall > 0L && wallNow < previousWall) {
                throw IllegalArgumentException("El reloj del equipo retrocedió; conecta el equipo o solicita revisión.")
            }
            wallNow
        }
        val committed = bootState.edit()
            .putLong("offline_clock_wall_ms", effectiveNow)
            .putLong("offline_clock_elapsed_ms", elapsedNow)
            .putInt("offline_clock_boot_count", bootCount)
            .commit()
        if (!committed) throw IllegalStateException("No se pudo guardar el control horario seguro.")
        return effectiveNow
    }

'''
    if anchor not in prefs:
        raise SystemExit("Prefs insertion anchor not found")
    prefs = prefs.replace(anchor, addition + anchor, 1)
    prefs_path.write_text(prefs, encoding="utf-8")

main = main_path.read_text(encoding="utf-8")
if "El Android ID de esta autorización no coincide" not in main:
    old = '''        require(p.optString("deviceId")==prefs.deviceId && p.optString("jti").isNotBlank() && p.optString("lockCommandId").isNotBlank())
        val now=System.currentTimeMillis()
'''
    new = '''        require(p.optString("deviceId")==prefs.deviceId && p.optString("jti").isNotBlank() && p.optString("lockCommandId").isNotBlank())
        val localAndroidId = Settings.Secure.getString(contentResolver, Settings.Secure.ANDROID_ID) ?: ""
        require(localAndroidId.isNotBlank() && p.optString("androidId")==localAndroidId) {
            "El Android ID de esta autorización no coincide con este equipo."
        }
        val bootCount = runCatching { Settings.Global.getInt(contentResolver, Settings.Global.BOOT_COUNT) }.getOrDefault(-1)
        val now = prefs.trustedOfflineNow(
            System.currentTimeMillis(), android.os.SystemClock.elapsedRealtime(), bootCount
        )
'''
    if old not in main:
        raise SystemExit("MainActivity verification block mismatch")
    main = main.replace(old, new, 1)

old = '''        verifyOfflineAuthorization(raw)
        prefs.pendingOfflineUnlockToken=raw; prefs.manualUnlockPendingSync=true; prefs.protectionActive=false
'''
new = '''        val authorization = verifyOfflineAuthorization(raw)
        if (!prefs.consumeOfflineUnlockId(authorization.optString("jti"))) {
            return "Esta autorización ya fue utilizada o el registro local no está disponible. Solicita una nueva."
        }
        prefs.pendingOfflineUnlockToken=raw; prefs.manualUnlockPendingSync=true; prefs.protectionActive=false
'''
if old not in main:
    raise SystemExit("MainActivity release block mismatch")
main = main.replace(old, new, 1)
main_path.write_text(main, encoding="utf-8")

gradle = root / "android/app/build.gradle.kts"
g = gradle.read_text(encoding="utf-8")
import re
g, c1 = re.subn(r'(?m)^(\s*versionCode\s*=\s*)70\s*$', r'\g<1>71', g, count=1)
g, c2 = re.subn(r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r3"\s*$', r'\g<1>"1.4.11-offline-unlock-r4"', g, count=1)
if c1 != 1 or c2 != 1:
    raise SystemExit(f"Unexpected release version base: code={c1}, name={c2}")
gradle.write_text(g, encoding="utf-8")
print("PASS: durable jti replay guard, Android ID binding, rollback-resistant clock high-water mark, version 1.4.11-r4")
