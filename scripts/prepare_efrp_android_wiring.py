#!/usr/bin/env python3
"""Wire authenticated EFRP delivery into the actual r11 Retrofit and enrollment paths."""
from pathlib import Path
import re
import xml.etree.ElementTree as ET

base = Path("buildsrc/CREDIXCEL-Control/android/app/src/main/java/com/credixcel/control")
api_path = base / "network/Api.kt"
main_path = base / "MainActivity.kt"
manifest_path = base.parents[3] / "AndroidManifest.xml"
for path in (api_path, main_path, manifest_path):
    if not path.is_file():
        raise SystemExit("EFRP_WIRING_FAIL: falta " + str(path))

api = api_path.read_text(encoding="utf-8")
main = main_path.read_text(encoding="utf-8")

if "data class EfrpConfigRequest" not in api:
    interface_match = re.search(r"(?m)^interface CredixcelApi\s*\{", api)
    if not interface_match:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró interface CredixcelApi")
    models = """@Serializable
data class EfrpConfigRequest(
    val deviceId: String,
    val deviceToken: String,
    val androidId: String
)

@Serializable
data class EfrpConfigResponse(
    val configured: Boolean = false,
    val enabled: Boolean = false,
    val accounts: List<String> = emptyList(),
    val error: String? = null
)

"""
    api = api[:interface_match.start()] + models + api[interface_match.start():]

if "suspend fun efrpConfig(" not in api:
    sync_match = re.search(
        r'(?m)^    @POST\("/api/device/sync"\)\s*\n    suspend fun sync\(@Body body: Map<String, String>\): DeviceState\s*$',
        api,
    )
    if not sync_match:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró la declaración real sync de Retrofit")
    method = '\n\n    @POST("/api/device/efrp/config")\n    suspend fun efrpConfig(@Body body: EfrpConfigRequest): EfrpConfigResponse'
    api = api[:sync_match.end()] + method + api[sync_match.end():]

if "import com.credixcel.control.network.EfrpConfigRequest" not in main:
    anchor = "import com.credixcel.control.network.EnrollRequest"
    if anchor not in main:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró import EnrollRequest")
    main = main.replace(anchor, anchor + "\nimport com.credixcel.control.network.EfrpConfigRequest", 1)
if "import android.content.ComponentName" not in main:
    main = main.replace("import android.content.Intent", "import android.content.Intent\nimport android.content.ComponentName", 1)
if "import android.content.pm.PackageManager" not in main:
    main = main.replace("import android.content.ComponentName", "import android.content.ComponentName\nimport android.content.pm.PackageManager", 1)

startup_anchor = "        prefs = Prefs(this)"
if "EFRP_HIDE_EXISTING_ENROLLMENT" not in main:
    if startup_anchor not in main:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró inicialización real de Prefs")
    startup = """        prefs = Prefs(this)
        // EFRP_HIDE_EXISTING_ENROLLMENT: hide only the drawer alias on already-enrolled devices.
        if (!prefs.deviceId.isNullOrBlank() && !prefs.token.isNullOrBlank()) {
            packageManager.setComponentEnabledSetting(
                ComponentName(packageName, "$packageName.LauncherAlias"),
                PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                PackageManager.DONT_KILL_APP
            )
        }"""
    main = main.replace(startup_anchor, startup, 1)

if "EFRP_SERVER_POLICY_APPLIED" not in main:
    sync_anchor = """                                    val state = buildApi(server).sync(
                                        mapOf("deviceId" to id, "deviceToken" to token)
                                    )"""
    if sync_anchor not in main:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró la llamada sync real de MainActivity")
    sync_code = """                                    val state = buildApi(server).sync(
                                        mapOf("deviceId" to id, "deviceToken" to token)
                                    )
                                    // EFRP_SERVER_POLICY_APPLIED: fetch only after authenticated device sync.
                                    try {
                                        val androidId = Settings.Secure.getString(contentResolver, Settings.Secure.ANDROID_ID)
                                            ?: error("No se pudo leer ANDROID_ID")
                                        val policy = buildApi(server).efrpConfig(EfrpConfigRequest(id, token, androidId))
                                        if (policy.configured && policy.enabled && policy.accounts.isNotEmpty()) {
                                            val applied = DeviceActions.applyFrpPolicy(this@MainActivity, true, policy.accounts)
                                            if (applied) info = "EFRP_SERVER_POLICY_APPLIED: protección FRP confirmada por Android."
                                            else info = "Sincronización correcta; Android no pudo confirmar la política EFRP."
                                        } else if (!policy.configured) {
                                            info = "Sincronización correcta; EFRP no está configurada en el servidor."
                                        } else {
                                            info = "Sincronización correcta; la política EFRP del servidor está deshabilitada."
                                        }
                                    } catch (efrpError: Exception) {
                                        // Fail closed: network/config errors never clear or weaken an existing policy.
                                        Log.w("CREDIXCEL_EFRP", "EFRP fetch/apply failed", efrpError)
                                    }"""
    main = main.replace(sync_anchor, sync_code, 1)

if "EFRP_ENROLLMENT_POLICY_APPLIED" not in main:
    enroll_anchor = "                                    info = confirmServerEnrollment(prefs, server)"
    if enroll_anchor not in main:
        raise SystemExit("EFRP_WIRING_FAIL: no se encontró confirmación de enrolamiento r11")
    enroll_code = """                                    info = confirmServerEnrollment(prefs, server)
                                    // EFRP_ENROLLMENT_POLICY_APPLIED: apply after server confirms enrollment.
                                    try {
                                        val androidId = Settings.Secure.getString(contentResolver, Settings.Secure.ANDROID_ID)
                                            ?: error("No se pudo leer ANDROID_ID")
                                        val policy = buildApi(server).efrpConfig(
                                            EfrpConfigRequest(response.deviceId, response.deviceToken, androidId)
                                        )
                                        if (policy.configured && policy.enabled && policy.accounts.isNotEmpty()) {
                                            val applied = DeviceActions.applyFrpPolicy(this@MainActivity, true, policy.accounts)
                                            info = if (applied) "Enrolamiento confirmado. EFRP confirmada por Android."
                                                else "Enrolamiento confirmado; Android no confirmó la política EFRP."
                                        } else {
                                            info = "Enrolamiento confirmado; EFRP no está habilitada en el servidor."
                                        }
                                    } catch (efrpError: Exception) {
                                        Log.w("CREDIXCEL_EFRP", "EFRP enrollment apply failed", efrpError)
                                        info = "Enrolamiento confirmado; EFRP pendiente de sincronización."
                                    }
                                    packageManager.setComponentEnabledSetting(
                                        ComponentName(packageName, "$packageName.LauncherAlias"),
                                        PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                                        PackageManager.DONT_KILL_APP
                                    )"""
    main = main.replace(enroll_anchor, enroll_code, 1)

ET.register_namespace("android", "http://schemas.android.com/apk/res/android")
tree = ET.parse(manifest_path)
app = tree.getroot().find("application")
ns = "{http://schemas.android.com/apk/res/android}"
launcher = None if app is None else next(
    (x for x in app.findall("activity-alias") if x.get(ns + "name") in (".LauncherAlias", "com.credixcel.control.LauncherAlias")),
    None,
)
if launcher is None:
    raise SystemExit("EFRP_WIRING_FAIL: no existe LauncherAlias en el manifest r11")

api_path.write_text(api, encoding="utf-8")
main_path.write_text(main, encoding="utf-8")

checks = {
    "request_model": "data class EfrpConfigRequest" in api,
    "response_model": "data class EfrpConfigResponse" in api,
    "retrofit_endpoint": 'suspend fun efrpConfig(@Body body: EfrpConfigRequest): EfrpConfigResponse' in api,
    "sync_efrp_call": "EFRP_SERVER_POLICY_APPLIED" in main and "buildApi(server).efrpConfig(EfrpConfigRequest(id, token, androidId))" in main,
    "enrollment_efrp_call": "EFRP_ENROLLMENT_POLICY_APPLIED" in main and "EfrpConfigRequest(response.deviceId, response.deviceToken, androidId)" in main,
    "launcher_alias_disabled": "COMPONENT_ENABLED_STATE_DISABLED" in main and "EFRP_HIDE_EXISTING_ENROLLMENT" in main,
    "sync_password_gated": "enabled = hasCredentials && !busy && configUnlocked," in main,
    "locktask_source_untouched": "activateKiosk()" in main and "releaseKiosk()" in main,
    "android_id_binding": "Settings.Secure.ANDROID_ID" in main,
    "no_clear_on_error": "network/config errors never clear or weaken an existing policy" in main,
}
for key, ok in checks.items():
    print("EFRP_WIRING_" + key.upper() + "=" + ("PASS" if ok else "FAIL"))
if not all(checks.values()):
    raise SystemExit("EFRP_WIRING_FAIL: validación de integración incompleta")
print("EFRP_WIRING_RESULT=PASS")
