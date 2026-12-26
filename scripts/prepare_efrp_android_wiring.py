#!/usr/bin/env python3
"""Wire authenticated server-delivered EFRP policy into the Android sync path."""
from pathlib import Path

base = Path("buildsrc/CREDIXCEL-Control/android/app/src/main/java/com/credixcel/control")
api_path = base / "network/Api.kt"
main_path = base / "MainActivity.kt"
for path in (api_path, main_path):
    if not path.is_file():
        raise SystemExit("EFRP_WIRING_FAIL: falta " + str(path))

api = api_path.read_text(encoding="utf-8")
main = main_path.read_text(encoding="utf-8")
if "import com.credixcel.control.network.EfrpConfigRequest" not in main:
    main = main.replace("import com.credixcel.control.network.EnrollRequest", "import com.credixcel.control.network.EnrollRequest\nimport com.credixcel.control.network.EfrpConfigRequest", 1)
main_marker = "EFRP_SERVER_POLICY_APPLIED"

if "data class EfrpConfigRequest" not in api:
    import re
    match = re.search(r"(?m)^\\s*@Serializable\\s*\\ndata class [A-Za-z0-9_]+\\(", api)
    if not match:
        match = re.search(r"(?m)^data class [A-Za-z0-9_]+\\(", api)
    if not match:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró un modelo serializable para insertar los DTO EFRP")
    models = """@Serializable data class EfrpConfigRequest(val deviceId: String, val deviceToken: String, val androidId: String)
@Serializable data class EfrpConfigResponse(val configured: Boolean = false, val enabled: Boolean = false, val accounts: List<String> = emptyList(), val error: String? = null)
"""
    api = api[:match.start()] + models + api[match.start():]

if "suspend fun efrpConfig(" not in api:
    anchor = '    @POST("/api/device/sync") suspend fun sync(@Body body: Map<String,String>): DeviceState'
    if anchor not in api:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró el método sync de Retrofit")
    api = api.replace(anchor, anchor + '\n    @POST("/api/device/efrp/config") suspend fun efrpConfig(@Body body: EfrpConfigRequest): EfrpConfigResponse', 1)

if main_marker not in main:
    anchor = '                                    val state = buildApi(server).sync(mapOf("deviceId" to id, "deviceToken" to token))'
    if anchor not in main:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró la llamada sync en MainActivity")
    replacement = """                                    val api = buildApi(server)
                                    val state = api.sync(mapOf("deviceId" to id, "deviceToken" to token))
                                    lastStatus = state.status
                                    contractStatus = state.contractStatus
                                    serverMessage = state.message.orEmpty()
                                    info = "Sincronización completada correctamente."
                                    // EFRP_SERVER_POLICY_APPLIED: apply only after authenticated server confirmation
                                    // enrollment, Device Owner and the exact Android identity.
                                    try {
                                        val androidId = Settings.Secure.getString(contentResolver, Settings.Secure.ANDROID_ID)
                                            ?: error("No se pudo leer ANDROID_ID")
                                        val policy = api.efrpConfig(EfrpConfigRequest(id, token, androidId))
                                        if (policy.configured && policy.enabled && policy.accounts.isNotEmpty()) {
                                            val applied = DeviceActions.applyFrpPolicy(this@MainActivity, true, policy.accounts)
                                            info = if (applied) "EFRP_SERVER_POLICY_APPLIED: protección FRP confirmada por Android." else "Sincronización correcta; Android no pudo confirmar la política EFRP."
                                        } else if (!policy.configured) {
                                            info = "Sincronización correcta; EFRP no está configurado en el servidor."
                                        } else {
                                            info = "Sincronización correcta; la política EFRP del servidor está deshabilitada."
                                        }
                                    } catch (efrpError: Exception) {
                                        // Fail closed: network/config errors never clear or weaken an existing policy.
                                        info = "Sincronización correcta; EFRP no aplicado: " + (efrpError.localizedMessage ?: efrpError.javaClass.simpleName)
                                    }"""
    main = main.replace(anchor, replacement, 1)

# Apply EFRP immediately after successful enrollment; this does not unlock protected settings.
enroll_anchor = '''                                    FcmTokenRegistrar.register(this@MainActivity, prefs)
                                    deviceId = response.deviceId
                                    hasCredentials = true
                                    lastStatus = response.status
                                    contractStatus = "Consultar al sincronizar"
                                    serverMessage = response.message
                                    info = "Enrolamiento completado. Ya puedes sincronizar el estado del panel."'''
if "EFRP_ENROLLMENT_POLICY_APPLIED" not in main:
    if enroll_anchor not in main:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró el bloque exacto de enrolamiento")
    enroll_replacement = '''                                    FcmTokenRegistrar.register(this@MainActivity, prefs)
                                    deviceId = response.deviceId
                                    hasCredentials = true
                                    lastStatus = response.status
                                    contractStatus = "Consultar al sincronizar"
                                    serverMessage = response.message
                                    // EFRP_ENROLLMENT_POLICY_APPLIED: independent of config editor password.
                                    try {
                                        val androidId = Settings.Secure.getString(contentResolver, Settings.Secure.ANDROID_ID)
                                            ?: error("No se pudo leer ANDROID_ID")
                                        val policy = buildApi(server).efrpConfig(EfrpConfigRequest(response.deviceId, response.deviceToken, androidId))
                                        if (policy.configured && policy.enabled && policy.accounts.isNotEmpty()) {
                                            val applied = DeviceActions.applyFrpPolicy(this@MainActivity, true, policy.accounts)
                                            info = if (applied) "Enrolamiento completado. EFRP confirmada por Android." else "Enrolamiento completado; Android no confirmó la política EFRP."
                                        } else {
                                            info = "Enrolamiento completado; EFRP no está habilitada en el servidor de pruebas."
                                        }
                                    } catch (efrpError: Exception) {
                                        info = "Enrolamiento completado; EFRP no aplicada: " + (efrpError.localizedMessage ?: efrpError.javaClass.simpleName)
                                    }'''
    main = main.replace(enroll_anchor, enroll_replacement, 1)

# Preserve the r11 password gate on configuration and manual synchronization controls.
if "import android.content.ComponentName" not in main:
    main = main.replace("import android.content.Intent", "import android.content.Intent\nimport android.content.ComponentName", 1)
if "import android.content.pm.PackageManager" not in main:
    main = main.replace("import android.content.ComponentName", "import android.content.ComponentName\nimport android.content.pm.PackageManager", 1)

# Existing enrolled installs also hide the alias on next app start.
startup_anchor = "        val prefs = Prefs(this)"
if "EFRP_HIDE_EXISTING_ENROLLMENT" not in main:
    if startup_anchor not in main:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró inicialización de Prefs")
    main = main.replace(startup_anchor, startup_anchor + """
        // EFRP_HIDE_EXISTING_ENROLLMENT: keep the package and Settings entry available.
        if (!prefs.deviceId.isNullOrBlank() && !prefs.token.isNullOrBlank()) {
            packageManager.setComponentEnabledSetting(
                ComponentName(packageName, "$packageName.LauncherAlias"),
                PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                PackageManager.DONT_KILL_APP
            )
        }
""", 1)
# Restore a dedicated launcher alias: hide only the app-drawer icon after enrollment.
manifest_path = base.parents[3] / "AndroidManifest.xml"
if not manifest_path.is_file():
    raise SystemExit("EFRP_WIRING_FAIL: no se encontró AndroidManifest.xml")
import xml.etree.ElementTree as ET
ET.register_namespace("android", "http://schemas.android.com/apk/res/android")
tree = ET.parse(manifest_path)
app = tree.getroot().find("application")
if app is None:
    raise SystemExit("EFRP_WIRING_FAIL: manifest sin application")
android_ns = "{http://schemas.android.com/apk/res/android}"
main_activity = next((x for x in app.findall("activity") if x.get(android_ns + "name") in (".MainActivity", "com.credixcel.control.MainActivity")), None)
if main_activity is None:
    raise SystemExit("EFRP_WIRING_FAIL: no se encontró MainActivity en manifest")
for intent_filter in list(main_activity.findall("intent-filter")):
    actions = {x.get(android_ns + "name") for x in intent_filter.findall("action")}
    categories = {x.get(android_ns + "name") for x in intent_filter.findall("category")}
    if "android.intent.action.MAIN" in actions and "android.intent.category.LAUNCHER" in categories:
        main_activity.remove(intent_filter)
launcher = next((x for x in app.findall("activity-alias") if x.get(android_ns + "name") == ".LauncherAlias"), None)
if launcher is None:
    launcher = ET.SubElement(app, "activity-alias", {android_ns + "name": ".LauncherAlias", android_ns + "targetActivity": ".MainActivity", android_ns + "enabled": "true", android_ns + "exported": "true"})
if not any("android.intent.category.LAUNCHER" in [x.get(android_ns + "name") for x in f.findall("category")] for f in launcher.findall("intent-filter")):
    intent = ET.SubElement(launcher, "intent-filter")
    ET.SubElement(intent, "action", {android_ns + "name": "android.intent.action.MAIN"})
    ET.SubElement(intent, "category", {android_ns + "name": "android.intent.category.LAUNCHER"})
tree.write(manifest_path, encoding="utf-8", xml_declaration=True)
if "EFRP_LAUNCHER_ALIAS_READY" not in main:
    hide_code = '''                                    // EFRP_LAUNCHER_ALIAS_READY: keep MainActivity enabled; disable only launcher alias.
                                    packageManager.setComponentEnabledSetting(
                                        ComponentName(packageName, "$packageName.LauncherAlias"),
                                        PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                                        PackageManager.DONT_KILL_APP
                                    )
'''
    if enroll_replacement not in main:
        raise SystemExit("EFRP_WIRING_FAIL: no se pudo insertar ocultamiento de launcher")
    main = main.replace(enroll_replacement, enroll_replacement + "\n" + hide_code.rstrip(), 1)
main_path.write_text(main, encoding="utf-8")

# Remove the trailing generic sync-status assignment so it cannot overwrite EFRP.
generic_status = '''                                    lastStatus = state.status
                                    contractStatus = state.contractStatus
                                    serverMessage = state.message.orEmpty()
                                    info = "Sincronización completada correctamente."
'''
first_status = main.find(generic_status)
last_status = main.rfind(generic_status)
if first_status >= 0 and last_status > first_status:
    main = main[:last_status] + main[last_status + len(generic_status):]

api_path.write_text(api, encoding="utf-8")
main_path.write_text(main, encoding="utf-8")

api_check = api_path.read_text(encoding="utf-8")
main_check = main_path.read_text(encoding="utf-8")
checks = {
    "request_model": "data class EfrpConfigRequest" in api_check,
    "response_model": "data class EfrpConfigResponse" in api_check,
    "authenticated_endpoint": '"/api/device/efrp/config"' in api_check,
    "enrollment_efrp_call": "EFRP_ENROLLMENT_POLICY_APPLIED" in main_check and "buildApi(server).efrpConfig(" in main_check,
    "launcher_alias_disabled": "EFRP_LAUNCHER_ALIAS_READY" in main_check and "COMPONENT_ENABLED_STATE_DISABLED" in main_check,
    "sync_password_gated": "enabled = hasCredentials && !busy && configUnlocked," in main_check,
    "sync_path_call": "api.efrpConfig(" in main_check,
    "android_id_binding": "Settings.Secure.ANDROID_ID" in main_check,
    "policy_after_server_response": "policy.configured && policy.enabled" in main_check,
    "device_owner_helper": "DeviceActions.applyFrpPolicy(this@MainActivity, true, policy.accounts)" in main_check,
    "no_clear_on_error": "network/config errors never clear" in main_check,
    "sync_status_before_efrp": main_check.index('info = "Sincronización completada correctamente."') < main_check.index("EFRP_SERVER_POLICY_APPLIED"),
    "efrp_result_not_overwritten": 'info = "Sincronización completada correctamente."' not in main_check[main_check.index("EFRP_SERVER_POLICY_APPLIED"):main_check.index("} catch (e: Exception)", main_check.index("EFRP_SERVER_POLICY_APPLIED"))],
}
for key, ok in checks.items():
    print("EFRP_WIRING_" + key.upper() + "=" + ("PASS" if ok else "FAIL"))
if not all(checks.values()):
    raise SystemExit("EFRP_WIRING_FAIL: validación de integración incompleta")
print("EFRP_WIRING_RESULT=PASS")
