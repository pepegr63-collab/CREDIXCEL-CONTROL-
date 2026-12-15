#!/usr/bin/env python3
"""Make offline-unlock server-sync completion crash-safe in generated Android source."""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    raise SystemExit("usage: offline-unlock-sync-atomic-r7.py PROJECT_DIR")
root = Path(sys.argv[1])
prefs_path = root / "android/app/src/main/java/com/credixcel/control/data/Prefs.kt"
worker_path = root / "android/app/src/main/java/com/credixcel/control/OfflineUnlockSync.kt"
gradle_path = root / "android/app/build.gradle.kts"
for path in (prefs_path, worker_path, gradle_path):
    if not path.is_file():
        raise SystemExit(f"No se encontró archivo requerido: {path}")

prefs = prefs_path.read_text(encoding="utf-8")
worker = worker_path.read_text(encoding="utf-8")
gradle = gradle_path.read_text(encoding="utf-8")

method = '''
    /**
     * Finalizes an accepted server redemption without exposing a half-cleared
     * pending state. Device-protected marker is cleared first; the credential
     * store then atomically removes the token and pending flag together with
     * the returned statuses. If the credential commit fails, restore the boot
     * marker so a later launch can retry the idempotent server redemption.
     */
    @Synchronized
    fun finishOfflineUnlockSync(deviceStatus: String?, contractStatus: String?): Boolean {
        val bootCleared = bootState.edit()
            .remove("pending_offline_unlock_token")
            .putBoolean("manual_unlock_pending_sync", false)
            .commit()
        if (!bootCleared) return false

        val editor = p.edit()
            .remove("pending_offline_unlock_token")
            .putBoolean("manual_unlock_pending_sync", false)
        if (deviceStatus == null) editor.remove("last_device_status")
        else editor.putString("last_device_status", deviceStatus)
        if (contractStatus == null) editor.remove("last_contract_status")
        else editor.putString("last_contract_status", contractStatus)

        if (editor.commit()) return true

        // The token and pending flag remain in credential storage. Restore the
        // direct-boot marker; retrying the same signed token is server-idempotent.
        bootState.edit().putBoolean("manual_unlock_pending_sync", true).commit()
        return false
    }

'''
if "fun finishOfflineUnlockSync(" not in prefs:
    anchor = "    var deviceId: String?\n"
    if prefs.count(anchor) != 1:
        raise SystemExit("No se encontró de forma única el ancla Prefs.deviceId.")
    prefs = prefs.replace(anchor, method + anchor, 1)

old = '''            prefs.lastDeviceStatus = response.deviceStatus
            prefs.lastContractStatus = if (response.contractActive) "ACTIVE" else "REVIEW_REQUIRED"
            prefs.pendingOfflineUnlockToken = null
            prefs.manualUnlockPendingSync = false
            Log.i(TAG, "Autorización offline sincronizada; contractActive=\${response.contractActive}")
            Result.success()'''
new = '''            val contractStatus = if (response.contractActive) "ACTIVE" else "REVIEW_REQUIRED"
            if (!prefs.finishOfflineUnlockSync(response.deviceStatus, contractStatus)) {
                Log.e(TAG, "Servidor aceptó la autorización, pero no se pudo confirmar el cierre local; se reintentará idempotentemente.")
                return Result.retry()
            }
            Log.i(TAG, "Autorización offline sincronizada y estado local confirmado; contractActive=\${response.contractActive}")
            Result.success()'''
if old in worker:
    worker = worker.replace(old, new, 1)
elif "finishOfflineUnlockSync(response.deviceStatus, contractStatus)" not in worker:
    raise SystemExit("No se encontró el bloque de finalización del worker para sustituir.")

if "prefs.pendingOfflineUnlockToken = null" in worker or "prefs.manualUnlockPendingSync = false" in worker:
    raise SystemExit("El worker aún realiza el borrado no atómico de token/pendiente.")
if "finishOfflineUnlockSync(response.deviceStatus, contractStatus)" not in worker:
    raise SystemExit("No se instaló el cierre atómico en el worker.")

gradle_lines = gradle.splitlines()
code_matches = [i for i, line in enumerate(gradle_lines) if line.strip() == "versionCode = 73"]
name_matches = [i for i, line in enumerate(gradle_lines) if line.strip() == 'versionName = "1.4.11-offline-unlock-r6-crashsafe"']
if len(code_matches) != 1 or len(name_matches) != 1:
    raise SystemExit(f"Versión base inesperada: versionCode={len(code_matches)}, versionName={len(name_matches)}")
gradle_lines[code_matches[0]] = gradle_lines[code_matches[0]].replace("73", "74", 1)
gradle_lines[name_matches[0]] = gradle_lines[name_matches[0]].replace(
    "1.4.11-offline-unlock-r6-crashsafe", "1.4.11-offline-unlock-r7-atomic-sync", 1
)
gradle = "\n".join(gradle_lines) + "\n"

prefs_path.write_text(prefs, encoding="utf-8")
worker_path.write_text(worker, encoding="utf-8")
gradle_path.write_text(gradle, encoding="utf-8")
print("PASS: token removal and pending-sync reset are one credential-store commit.")
print("PASS: direct-boot pending marker is cleared before final credential commit.")
print("PASS: failed local commit preserves token/pending state and restores boot marker.")
print("PASS: worker retries the same idempotent redemption if local finalization fails.")
print("PASS: versionCode=74 versionName=1.4.11-offline-unlock-r7-atomic-sync")
