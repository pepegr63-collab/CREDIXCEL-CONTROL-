#!/usr/bin/env python3
"""Restore the per-device server-verified configuration password guard."""
from pathlib import Path
import re
import sys

if len(sys.argv) != 2:
    raise SystemExit("Uso: restore_config_password_guard.py PROJECT_DIR")

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"
api_file = base / "network/Api.kt"
main_file = base / "MainActivity.kt"

for path in (api_file, main_file):
    if not path.is_file():
        raise SystemExit(f"CONFIG_GUARD_FAIL: falta {path}")

api = api_file.read_text(encoding="utf-8")
main = main_file.read_text(encoding="utf-8")

def insert_once(source: str, marker: str, addition: str, label: str) -> str:
    if addition.strip() in source:
        return source
    if marker not in source:
        raise SystemExit(f"CONFIG_GUARD_FAIL: no se encontró ancla {label}")
    return source.replace(marker, addition + marker, 1)

# The password is verified by the existing authenticated production-compatible API.
if "data class ConfigPasswordVerifyRequest" not in api:
    model_match = re.search(r"(?m)^@Serializable\\s*\\ndata class DeviceState", api)
    if not model_match:
        raise SystemExit("CONFIG_GUARD_FAIL: no se encontró el modelo DeviceState de r11")
    addition = """@Serializable
data class ConfigPasswordVerifyRequest(val deviceId: String, val deviceToken: String, val password: String)
@Serializable
data class ConfigPasswordVerifyResponse(val valid: Boolean)

"""
    api = api[:model_match.start()] + addition + api[model_match.start():]
if '"/api/device/config/verify"' not in api:
    api = insert_once(
        api,
        '    @POST("/api/device/efrp/config")',
        '    @POST("/api/device/config/verify") suspend fun verifyConfigPassword(@Body body: ConfigPasswordVerifyRequest): ConfigPasswordVerifyResponse\n',
        "EFRP endpoint"
    )

# Keep access ephemeral: every app launch starts locked; no password is stored locally.
# Keep the request model import explicit; Api.kt and MainActivity.kt are separate packages.
if "import com.credixcel.control.network.ConfigPasswordVerifyRequest" not in main:
    import_anchor = "import com.credixcel.control.network.EfrpConfigRequest"
    if import_anchor not in main:
        raise SystemExit("CONFIG_GUARD_FAIL: no se encontró el import EfrpConfigRequest")
    main = main.replace(
        import_anchor,
        import_anchor + "\nimport com.credixcel.control.network.ConfigPasswordVerifyRequest",
        1
    )

if "var configUnlocked by remember" not in main:
    state_anchor = '        var hasCredentials by remember { mutableStateOf(!prefs.deviceId.isNullOrBlank() && !prefs.token.isNullOrBlank()) }\n'
    state_addition = '''        var configUnlocked by remember { mutableStateOf(false) }
        var showConfigPasswordDialog by remember { mutableStateOf(false) }
        var enteredConfigPassword by remember { mutableStateOf("") }
        var configAccessMessage by remember { mutableStateOf("") }
'''
    main = insert_once(main, state_anchor, state_addition, "Compose credential state")

# Server and enrollment code are editable only before enrollment or after server password verification.
server_old = '''                        onValueChange = { server = it; prefs.serverUrl = it },
                        label = { Text("Servidor API") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true
'''
server_new = '''                        onValueChange = { server = it; prefs.serverUrl = it },
                        label = { Text("Servidor API") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        enabled = !hasCredentials || configUnlocked
'''
if "enabled = !hasCredentials || configUnlocked" not in main:
    if server_old not in main:
        raise SystemExit("CONFIG_GUARD_FAIL: no se encontró el campo Servidor API")
    main = main.replace(server_old, server_new, 1)

code_old = '''                        onValueChange = { code = it.uppercase().trim() },
                        label = { Text("Código de enrolamiento") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true
'''
code_new = '''                        onValueChange = { code = it.uppercase().trim() },
                        label = { Text("Código de enrolamiento") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        enabled = !hasCredentials || configUnlocked
'''
if "enabled = !hasCredentials || configUnlocked" not in main[main.find('label = { Text("Código de enrolamiento") }'):]:
    if code_old not in main:
        raise SystemExit("CONFIG_GUARD_FAIL: no se encontró el campo Código de enrolamiento")
    main = main.replace(code_old, code_new, 1)

# Add a visible unlock/relock control and a password dialog using the device token.
ui_marker = '                    Text("Estado del dispositivo: $lastStatus")'
ui_block = '''                    if (hasCredentials) {
                        OutlinedButton(
                            enabled = !busy,
                            onClick = {
                                if (configUnlocked) {
                                    configUnlocked = false
                                    configAccessMessage = "Configuración bloqueada nuevamente."
                                } else {
                                    enteredConfigPassword = ""
                                    showConfigPasswordDialog = true
                                }
                            },
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Text(if (configUnlocked) "Bloquear configuración" else "Desbloquear configuración")
                        }
                        if (configAccessMessage.isNotBlank()) {
                            Text(configAccessMessage, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    if (showConfigPasswordDialog) {
                        AlertDialog(
                            onDismissRequest = {
                                showConfigPasswordDialog = false
                                enteredConfigPassword = ""
                            },
                            title = { Text("Acceso administrativo") },
                            text = {
                                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text("Introduce la contraseña administrativa individual configurada desde el panel.")
                                    OutlinedTextField(
                                        value = enteredConfigPassword,
                                        onValueChange = { enteredConfigPassword = it },
                                        label = { Text("Contraseña administrativa") },
                                        singleLine = true
                                    )
                                }
                            },
                            confirmButton = {
                                TextButton(
                                    enabled = enteredConfigPassword.isNotBlank() && !busy,
                                    onClick = {
                                        scope.launch {
                                            busy = true
                                            try {
                                                val id = deviceId ?: prefs.deviceId ?: error("Falta el ID del equipo.")
                                                val token = prefs.token ?: error("Falta la credencial del equipo.")
                                                val result = buildApi(prefs.serverUrl).verifyConfigPassword(
                                                    ConfigPasswordVerifyRequest(id, token, enteredConfigPassword)
                                                )
                                                if (!result.valid) error("El servidor no autorizó el acceso.")
                                                configUnlocked = true
                                                configAccessMessage = "Configuración desbloqueada temporalmente."
                                                showConfigPasswordDialog = false
                                                enteredConfigPassword = ""
                                            } catch (e: Exception) {
                                                configAccessMessage = "Acceso denegado: " + (e.localizedMessage ?: e.javaClass.simpleName)
                                            } finally {
                                                busy = false
                                            }
                                        }
                                    }
                                ) { Text("Validar") }
                            },
                            dismissButton = {
                                TextButton(
                                    onClick = {
                                        showConfigPasswordDialog = false
                                        enteredConfigPassword = ""
                                    }
                                ) { Text("Cancelar") }
                            }
                        )
                    }

'''
if "title = { Text(\"Acceso administrativo\") }" not in main:
    main = insert_once(main, ui_marker, ui_block, "status UI")

# Enrolment is allowed for a fresh device; on an enrolled device it requires admin unlock.
main = main.replace(
    "enabled = !busy && code.isNotBlank(),",
    "enabled = !busy && code.isNotBlank() && (!hasCredentials || configUnlocked),",
    1
)
# Manual sync is protected by the same verified unlock.
sync_enabled = "enabled = hasCredentials && !busy,"
if sync_enabled in main:
    main = main.replace(sync_enabled, "enabled = hasCredentials && !busy && configUnlocked,", 1)
elif "enabled = hasCredentials && !busy && configUnlocked," not in main:
    raise SystemExit("CONFIG_GUARD_FAIL: no se encontró el control de sincronización")

# Successful re-enrolment must return the UI to locked state.
if "configUnlocked = false" not in main:
    anchor = "                                    hasCredentials = true\n"
    if anchor not in main:
        raise SystemExit("CONFIG_GUARD_FAIL: no se encontró confirmación de enrolamiento")
    main = main.replace(anchor, anchor + "                                    configUnlocked = false\n", 1)

api_file.write_text(api, encoding="utf-8")
main_file.write_text(main, encoding="utf-8")

# Fail the build if any of the security gates is missing or EFRP wiring was lost.
checks = {
    "server_field_locked": 'label = { Text("Servidor API") }' in main and "enabled = !hasCredentials || configUnlocked" in main,
    "enrollment_code_locked": 'label = { Text("Código de enrolamiento") }' in main and main.count("enabled = !hasCredentials || configUnlocked") >= 2,
    "manual_sync_locked": "enabled = hasCredentials && !busy && configUnlocked" in main,
    "password_dialog": "showConfigPasswordDialog" in main and "enteredConfigPassword" in main,
    "server_password_verification": '@POST("/api/device/config/verify")' in api and "verifyConfigPassword(" in main and "ConfigPasswordVerifyRequest(" in main,
    "password_not_persisted": "putString(\"config_password\"" not in main and "prefs.configPassword" not in main,
    "efrp_preserved": "buildApi(server).efrpConfig(EfrpConfigRequest(id, token, androidId))" in main and '"/api/device/efrp/config"' in api,
}
for name, ok in checks.items():
    print(f"CONFIG_GUARD_{name.upper()}={'PASS' if ok else 'FAIL'}")
if not all(checks.values()):
    raise SystemExit("CONFIG_GUARD_FAIL: falta una protección o se perdió la integración EFRP")
print("CONFIG_GUARD_RESULT=PASS")
