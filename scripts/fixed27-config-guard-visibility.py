#!/usr/bin/env python3
from pathlib import Path
import sys
if len(sys.argv) != 2: raise SystemExit("Uso: fixed27-config-guard-visibility.py PROJECT_DIR")
root=Path(sys.argv[1]); base=root/"android/app/src/main/java/com/credixcel/control"

api_file=base/"network/Api.kt"; api=api_file.read_text()
if "data class ConfigPasswordVerifyRequest" not in api:
    marker="interface CredixcelApi {"
    if marker not in api: raise SystemExit("No se encontró CredixcelApi")
    api=api.replace(marker, """@Serializable
data class ConfigPasswordVerifyRequest(val deviceId: String, val deviceToken: String, val password: String)
@Serializable
data class ConfigPasswordVerifyResponse(val valid: Boolean)

"""+marker,1)
if '"/api/device/config/verify"' not in api:
    marker='    @POST("/api/device/enrollment/complete")'
    if marker not in api: raise SystemExit("No se encontró endpoint enrollment/complete")
    api=api.replace(marker,'''    @POST("/api/device/config/verify")
    suspend fun verifyConfigPassword(@Body body: ConfigPasswordVerifyRequest): ConfigPasswordVerifyResponse

'''+marker,1)
api_file.write_text(api)

prefs_file=base/"data/Prefs.kt"; prefs=prefs_file.read_text()
if "var launcherHidden:" not in prefs:
    marker="    var protectionActive: Boolean"
    if marker not in prefs: raise SystemExit("No se encontró protectionActive")
    prefs=prefs.replace(marker,'''    /** Launcher visibility only; package, FCM and Device Owner stay enabled. */
    var launcherHidden: Boolean
        get() = p.getBoolean("launcher_hidden", false)
        set(value) { p.edit().putBoolean("launcher_hidden", value).commit() }

'''+marker,1)
prefs_file.write_text(prefs)

service_file=base/"messaging/CredixcelMessagingService.kt"; service=service_file.read_text()
if "setComponentEnabledSetting" not in service:
    if "import android.content.ComponentName" not in service:
        package_line = "package com.credixcel.control.messaging"
        if package_line not in service: raise SystemExit("No se encontró el paquete de CredixcelMessagingService")
        service = service.replace(package_line, package_line + "\n\nimport android.content.ComponentName", 1)
    marker='''                    "PING" -> serviceApi.acknowledgeCommand(
                        CommandAckRequest(deviceId, deviceToken, commandId, true, "PING_RECEIVED")
                    )
'''
    if marker not in service: raise SystemExit("No se encontró el bloque PING FCM")
    service=service.replace(marker,marker+'''                    "HIDE_APP", "SHOW_APP" -> {
                        val hide = claimed.action == "HIDE_APP"
                        val component = ComponentName(this@CredixcelMessagingService, MainActivity::class.java)
                        val success = runCatching {
                            packageManager.setComponentEnabledSetting(
                                component,
                                if (hide) android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED
                                else android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                                android.content.pm.PackageManager.DONT_KILL_APP
                            )
                            prefs.launcherHidden = hide
                            true
                        }.getOrDefault(false)
                        serviceApi.acknowledgeCommand(
                            CommandAckRequest(
                                deviceId, deviceToken, commandId, success,
                                if (success && hide) "APP_ICON_HIDDEN_PACKAGE_AND_SERVICES_REMAIN_ACTIVE"
                                else if (success) "APP_ICON_RESTORED"
                                else "APP_ICON_VISIBILITY_CHANGE_FAILED"
                            )
                        )
                    }
''',1)
service_file.write_text(service)

# Keep MainActivity enabled and toggle only a dedicated LAUNCHER alias.
# The existing ManagedHomeAlias (HOME) is deliberately left unchanged.
import xml.etree.ElementTree as ET
manifest_file=root/"android/app/src/main/AndroidManifest.xml"
ET.register_namespace("android", "http://schemas.android.com/apk/res/android")
tree=ET.parse(manifest_file)
manifest_root=tree.getroot()
app=manifest_root.find("application")
if app is None: raise SystemExit("No se encontró application en AndroidManifest.xml")
android_ns="{http://schemas.android.com/apk/res/android}"
main_activity=None
for node in app.findall("activity"):
    if node.get(android_ns+"name")==".MainActivity":
        main_activity=node
        break
if main_activity is None: raise SystemExit("No se encontró MainActivity en AndroidManifest.xml")
for intent in list(main_activity.findall("intent-filter")):
    categories=[x.get(android_ns+"name") for x in intent.findall("category")]
    if "android.intent.category.LAUNCHER" in categories:
        main_activity.remove(intent)
launcher=next((x for x in app.findall("activity-alias") if x.get(android_ns+"name")==".LauncherAlias"),None)
if launcher is None:
    launcher=ET.SubElement(app,"activity-alias",{
        android_ns+"name":".LauncherAlias",
        android_ns+"targetActivity":".MainActivity",
        android_ns+"enabled":"true",
        android_ns+"exported":"true"
    })
if not any("android.intent.category.LAUNCHER" in [c.get(android_ns+"name") for c in f.findall("category")] for f in launcher.findall("intent-filter")):
    intent=ET.SubElement(launcher,"intent-filter")
    ET.SubElement(intent,"action",{android_ns+"name":"android.intent.action.MAIN"})
    ET.SubElement(intent,"category",{android_ns+"name":"android.intent.category.LAUNCHER"})
tree.write(manifest_file,encoding="utf-8",xml_declaration=True)

# Toggle only LauncherAlias. Never disable MainActivity or ManagedHomeAlias.
old_visibility='''                        val component = ComponentName(this@CredixcelMessagingService, MainActivity::class.java)
                        val success = runCatching {
                            packageManager.setComponentEnabledSetting(
                                component,
                                if (hide) android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED
                                else android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                                android.content.pm.PackageManager.DONT_KILL_APP
                            )
                            prefs.launcherHidden = hide
                            true
                        }.getOrDefault(false)'''
new_visibility='''                        val activityComponent = ComponentName(this@CredixcelMessagingService, MainActivity::class.java)
                        val launcherAlias = ComponentName(packageName, "$packageName.LauncherAlias")
                        val success = runCatching {
                            packageManager.setComponentEnabledSetting(
                                activityComponent,
                                android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                                android.content.pm.PackageManager.DONT_KILL_APP
                            )
                            packageManager.setComponentEnabledSetting(
                                launcherAlias,
                                if (hide) android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED
                                else android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                                android.content.pm.PackageManager.DONT_KILL_APP
                            )
                            prefs.launcherHidden = hide
                            true
                        }.getOrDefault(false)'''
if old_visibility not in service:
    raise SystemExit("No se encontró bloque de visibilidad esperado para reemplazar")
service=service.replace(old_visibility,new_visibility,1)
service=service.replace('serviceApi.acknowledgeCommand(', 'acknowledgeWithRetry(serviceApi, ')
if "private suspend fun acknowledgeWithRetry(" not in service:
    helper='''    /** Retry final ACKs; the server treats identical final ACKs idempotently. */
    private suspend fun acknowledgeWithRetry(
        serviceApi: CredixcelApi,
        request: CommandAckRequest
    ) {
        var lastError: Exception? = null
        repeat(3) { attempt ->
            try {
                serviceApi.acknowledgeCommand(request)
                return
            } catch (error: Exception) {
                lastError = error
                if (attempt < 2) kotlinx.coroutines.delay(1_000L shl attempt)
            }
        }
        throw lastError ?: IllegalStateException("No se pudo confirmar la orden")
    }

'''
    anchor='    private fun launchCommandActivity(action: String, prefs: Prefs): Boolean {'
    if anchor not in service: raise SystemExit("No se encontró ancla para helper ACK")
    service=service.replace(anchor,helper+anchor,1)
service_file.write_text(service)

main_file=base/"MainActivity.kt"; main=main_file.read_text()
if "var configUnlocked by remember" not in main:
    anchor='''        var showAdminDialog by remember { mutableStateOf(false) }
        var adminStatus by remember { mutableStateOf("") }
'''
    if anchor not in main: raise SystemExit("No se encontró estado Compose")
    main=main.replace(anchor,anchor+'''        var configUnlocked by remember { mutableStateOf(false) }
        var showConfigPasswordDialog by remember { mutableStateOf(false) }
        var enteredConfigPassword by remember { mutableStateOf("") }
        var configAccessMessage by remember { mutableStateOf("") }
''',1)
    old='''                    OutlinedTextField(
                        value = server,
                        onValueChange = { server = it; prefs.serverUrl = it },
                        label = { Text("Servidor API") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true
                    )'''
    new='''                    OutlinedTextField(
                        value = server,
                        onValueChange = { server = it; prefs.serverUrl = it },
                        label = { Text("Servidor API") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        enabled = !hasCredentials || configUnlocked
                    )'''
    if old not in main: raise SystemExit("No se encontró campo servidor")
    main=main.replace(old,new,1)
    old='''                    OutlinedTextField(
                        value = code,
                        onValueChange = { code = it.uppercase().trim() },
                        label = { Text("Código de enrolamiento") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true
                    )'''
    new='''                    OutlinedTextField(
                        value = code,
                        onValueChange = { code = it.uppercase().trim() },
                        label = { Text("Código de enrolamiento") },
                        modifier = Modifier.fillMaxWidth(),
                        singleLine = true,
                        enabled = !hasCredentials || configUnlocked
                    )'''
    if old not in main: raise SystemExit("No se encontró campo código")
    main=main.replace(old,new,1)
    marker='''                    Button(
                        enabled = !busy,
                        onClick = {
                            val owner = DeviceActions.isDeviceOwner(this@MainActivity)'''
    if marker not in main: raise SystemExit("No se encontró botón admin")
    ui='''                    if (hasCredentials) {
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
                        ) { Text(if (configUnlocked) "Bloquear configuración" else "Desbloquear configuración") }
                        if (configAccessMessage.isNotBlank()) Text(configAccessMessage, style = MaterialTheme.typography.bodySmall)
                    }
                    if (showConfigPasswordDialog) {
                        AlertDialog(
                            onDismissRequest = { showConfigPasswordDialog = false; enteredConfigPassword = "" },
                            title = { Text("Acceso administrativo") },
                            text = {
                                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text("Introduce la contraseña individual configurada desde el panel.")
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
                                                val result = buildApi(server).verifyConfigPassword(
                                                    com.credixcel.control.network.ConfigPasswordVerifyRequest(id, token, enteredConfigPassword)
                                                )
                                                if (!result.valid) error("El servidor no autorizó el acceso.")
                                                configUnlocked = true
                                                configAccessMessage = "Configuración desbloqueada temporalmente."
                                                showConfigPasswordDialog = false
                                                enteredConfigPassword = ""
                                            } catch (e: Exception) {
                                                configAccessMessage = "Acceso denegado: " + (e.localizedMessage ?: e.javaClass.simpleName)
                                            } finally { busy = false }
                                        }
                                    }
                                ) { Text("Validar") }
                            },
                            dismissButton = {
                                TextButton(onClick = { showConfigPasswordDialog = false; enteredConfigPassword = "" }) { Text("Cancelar") }
                            }
                        )
                    }

'''
    main=main.replace(marker,ui+marker,1)
    if "enabled = !busy && code.isNotBlank()," not in main: raise SystemExit("No se encontró botón enrolar")
    main=main.replace("enabled = !busy && code.isNotBlank(),","enabled = !busy && code.isNotBlank() && (!hasCredentials || configUnlocked),",1)
    if "enabled = hasCredentials && !busy," not in main: raise SystemExit("No se encontró botón sync")
    main=main.replace("enabled = hasCredentials && !busy,","enabled = hasCredentials && !busy && configUnlocked,",1)
    main=main.replace('''                    Text("Administración autorizada de dispositivos financiados")''','''                    Text("Administración autorizada de dispositivos financiados")
                    if (hasCredentials && !configUnlocked) {
                        Text("La configuración y la sincronización manual están protegidas por contraseña.")
                    }''',1)
main_file.write_text(main)
print("PASS: FCM HIDE_APP/SHOW_APP y acceso de configuración protegido por contraseña del servidor.")
