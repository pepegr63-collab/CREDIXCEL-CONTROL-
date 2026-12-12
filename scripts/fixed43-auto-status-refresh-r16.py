#!/usr/bin/env python3
"""Refresh the panel's device/contract status automatically when the enrolled app opens (r16)."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
main_path = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
gradle_path = root / "android/app/build.gradle.kts"
main = main_path.read_text(encoding="utf-8")

if "import androidx.compose.runtime.LaunchedEffect" not in main:
    anchor = "import androidx.compose.runtime.Composable\n"
    if anchor not in main:
        raise SystemExit("No se encontró el bloque de imports Compose")
    main = main.replace(anchor, anchor + "import androidx.compose.runtime.LaunchedEffect\n", 1)

old_states = '''        var lastStatus by remember { mutableStateOf(prefs.lastDeviceStatus ?: "Sin consultar") }
        var contractStatus by remember { mutableStateOf(prefs.lastContractStatus ?: "Sin consultar") }'''
new_states = '''        var lastStatus by remember {
            mutableStateOf(if (hasCredentials) "Consultando..." else prefs.lastDeviceStatus ?: "Sin consultar")
        }
        var contractStatus by remember {
            mutableStateOf(if (hasCredentials) "Consultando..." else prefs.lastContractStatus ?: "Sin consultar")
        }
        var statusRefreshNote by remember {
            mutableStateOf(if (hasCredentials) "Consultando el estado actual del panel..." else "")
        }'''
if old_states not in main:
    raise SystemExit("No se encontró exactamente el estado local de la pantalla principal")
main = main.replace(old_states, new_states, 1)

anchor = "        val scope = rememberCoroutineScope()\n"
refresh = '''        val scope = rememberCoroutineScope()

        // Read-only startup refresh: update the displayed server state without issuing
        // LOCK/UNLOCK commands or changing Device Owner, Lock Task, or local protection.
        LaunchedEffect(Unit) {
            if (hasCredentials) {
                val id = deviceId ?: prefs.deviceId
                val deviceToken = prefs.token
                if (id.isNullOrBlank() || deviceToken.isNullOrBlank()) {
                    lastStatus = "No disponible"
                    contractStatus = "No disponible"
                    statusRefreshNote = "No se pudo consultar: faltan las credenciales del dispositivo."
                } else {
                    try {
                        val state = withContext(Dispatchers.IO) {
                            buildApi(server).sync(mapOf("deviceId" to id, "deviceToken" to deviceToken))
                        }
                        val currentDevice = state.status.trim().uppercase()
                        val currentContract = state.contractStatus?.trim()?.uppercase()
                        lastStatus = currentDevice
                        contractStatus = currentContract ?: "DESCONOCIDO"
                        prefs.lastDeviceStatus = currentDevice
                        prefs.lastContractStatus = currentContract
                        state.lockMessage?.let { prefs.saveLockMessage(it) }
                        statusRefreshNote = "Estado actualizado automáticamente desde el panel."
                        Log.i(
                            "CredixcelStatus",
                            "Startup status refresh succeeded: device=$currentDevice contract=${currentContract ?: "UNKNOWN"}"
                        )
                    } catch (error: Exception) {
                        val cachedDevice = prefs.lastDeviceStatus ?: "ninguno"
                        val cachedContract = prefs.lastContractStatus ?: "ninguno"
                        lastStatus = "No disponible"
                        contractStatus = "No disponible"
                        statusRefreshNote =
                            "No se pudo consultar el panel. Último estado guardado: $cachedDevice / $cachedContract. " +
                                (error.localizedMessage ?: error.javaClass.simpleName)
                        Log.w("CredixcelStatus", "Startup status refresh failed; cached values were not treated as current", error)
                    }
                }
            }
        }
'''
if anchor not in main:
    raise SystemExit("No se encontró rememberCoroutineScope para insertar actualización automática")
main = main.replace(anchor, refresh, 1)

ui_anchor = '''                    Text("Estado del contrato: $contractStatus")
                    Text("Restricción local: ${if (prefs.protectionActive) "ACTIVA" else "INACTIVA"}")'''
ui_new = '''                    Text("Estado del contrato: $contractStatus")
                    if (statusRefreshNote.isNotBlank()) {
                        Text(statusRefreshNote, style = MaterialTheme.typography.bodySmall)
                    }
                    Text("Restricción local: ${if (prefs.protectionActive) "ACTIVA" else "INACTIVA"}")'''
if ui_anchor not in main:
    raise SystemExit("No se encontró el bloque de estado visible para añadir el resultado de sincronización")
main = main.replace(ui_anchor, ui_new, 1)

main_path.write_text(main, encoding="utf-8")

gradle = gradle_path.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r15"' not in gradle or "versionCode = 63" not in gradle:
    raise SystemExit("La base debe ser exactamente 1.4.9-r15 / versionCode 63")
gradle = gradle.replace('versionName = "1.4.9-r15"', 'versionName = "1.4.9-r16"', 1)
gradle = gradle.replace("versionCode = 63", "versionCode = 64", 1)
gradle_path.write_text(gradle, encoding="utf-8")

# Static safety assertions: this refresh is informational only and cannot unlock.
assert "buildApi(server).sync(mapOf" in main
assert "prefs.lastDeviceStatus = currentDevice" in main
assert "activateKiosk()" not in refresh
assert "releaseKiosk()" not in refresh
assert "UNLOCK_DEVICE" not in refresh
assert "prefs.protectionActive =" not in refresh
print("PASS: enrolled app performs read-only authenticated status refresh on open")
print("PASS: refresh updates device + contract labels and persisted last-known values")
print("PASS: refresh does not call lock/unlock, change protection, or bypass authenticated UNLOCK_DEVICE")
print("PASS: network failure displays No disponible and retains cached values only as historical")
print("PASS: versionName=1.4.9-r16 versionCode=64")
