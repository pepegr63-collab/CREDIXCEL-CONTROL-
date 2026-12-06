from pathlib import Path
import sys

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"

# 1) Recovery-only setter: normal UI remains unable to edit the server after lock.
prefs = base / "data/Prefs.kt"
text = prefs.read_text(encoding="utf-8")
anchor = '    var serverUrl: String\n'
if 'fun setServerUrlForRecovery' not in text:
    if anchor not in text:
        raise SystemExit("Prefs.kt: no se encontró serverUrl")
    text = text.replace(
        anchor,
        '    /** Internal one-time migration path; never exposed in the customer UI. */\n'
        '    fun setServerUrlForRecovery(value: String) {\n'
        '        p.edit().putString("server_url", value.trim().trimEnd(\'/\')).commit()\n'
        '    }\n\n' + anchor,
        1
    )
prefs.write_text(text, encoding="utf-8")

# 2) Typed request/response and endpoint for a short-lived admin-issued recovery code.
api = base / "network/Api.kt"
text = api.read_text(encoding="utf-8")
dto_anchor = '@Serializable\ndata class FcmTokenRequest'
dto = '''@Serializable
data class ProductionRecoveryRequest(
    val recoveryCode: String,
    val androidId: String,
    val deviceName: String,
    val fcmToken: String,
    val deviceOwner: Boolean,
    val adminActive: Boolean
)

@Serializable
data class ProductionRecoveryResponse(
    val recovered: Boolean,
    val deviceId: String,
    val deviceToken: String,
    val enrollmentComplete: Boolean
)

'''
if "data class ProductionRecoveryRequest" not in text:
    if dto_anchor not in text:
        raise SystemExit("Api.kt: no se encontró FcmTokenRequest")
    text = text.replace(dto_anchor, dto + dto_anchor, 1)
method_anchor = 'interface CredixcelApi {\n'
method = '''interface CredixcelApi {
    @POST("/api/device/recovery/claim")
    suspend fun claimProductionRecovery(@Body body: ProductionRecoveryRequest): ProductionRecoveryResponse

'''
if "claimProductionRecovery" not in text:
    if method_anchor not in text:
        raise SystemExit("Api.kt: no se encontró CredixcelApi")
    text = text.replace(method_anchor, method, 1)
api.write_text(text, encoding="utf-8")

# 3) Explicit ADB-triggered recovery. It contacts the production URL directly,
# validates local Device Owner/admin state, and only then replaces staging credentials.
main = base / "MainActivity.kt"
text = main.read_text(encoding="utf-8")
constant_anchor = 'private const val DEFAULT_SERVER = "https://credixcel-control-server.onrender.com"\n'
if "EXTRA_PRODUCTION_RECOVERY_CODE" not in text:
    if constant_anchor not in text:
        raise SystemExit("MainActivity.kt: no se encontró DEFAULT_SERVER")
    text = text.replace(
        constant_anchor,
        constant_anchor + 'private const val EXTRA_PRODUCTION_RECOVERY_CODE = "com.credixcel.control.EXTRA_PRODUCTION_RECOVERY_CODE"\n',
        1
    )

# Capture and remove the one-time code before any async work.
oncreate_anchor = '        prefs = Prefs(this)\n'
if "val productionRecoveryCode =" not in text:
    if oncreate_anchor not in text:
        raise SystemExit("MainActivity.kt: no se encontró inicialización Prefs")
    text = text.replace(
        oncreate_anchor,
        oncreate_anchor +
        '        val productionRecoveryCode = intent?.getStringExtra(EXTRA_PRODUCTION_RECOVERY_CODE)?.trim()?.takeIf { it.isNotEmpty() }\n'
        '        intent?.removeExtra(EXTRA_PRODUCTION_RECOVERY_CODE)\n',
        1
    )

# Avoid sending the old FCM token to the staging backend during the recovery launch.
old_fcm_block = '''                if (!id.isNullOrBlank() && !deviceToken.isNullOrBlank()) {
                    kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.IO).launch {
                        runCatching {
                            buildApi(prefs.serverUrl).registerFcmToken(
                                com.credixcel.control.network.FcmTokenRequest(id, deviceToken, token)
                            )
                        }
                    }
                }
'''
new_fcm_block = '''                if (productionRecoveryCode == null && !id.isNullOrBlank() && !deviceToken.isNullOrBlank()) {
                    kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.IO).launch {
                        runCatching {
                            buildApi(prefs.serverUrl).registerFcmToken(
                                com.credixcel.control.network.FcmTokenRequest(id, deviceToken, token)
                            )
                        }
                    }
                }
'''
if old_fcm_block in text:
    text = text.replace(old_fcm_block, new_fcm_block, 1)
elif "productionRecoveryCode == null" not in text:
    raise SystemExit("MainActivity.kt: no se encontró el registro FCM inicial")

launch_anchor = '        setContent { if (lockScreenVisible) AdminLockScreen() else App(prefs) }\n'
if "runProductionRecovery(productionRecoveryCode)" not in text:
    if launch_anchor not in text:
        raise SystemExit("MainActivity.kt: no se encontró setContent")
    text = text.replace(
        launch_anchor,
        launch_anchor +
        '        productionRecoveryCode?.let { runProductionRecovery(it) }\n',
        1
    )

onnew_anchor = '    override fun onStart() {\n'
onnew = '''    override fun onNewIntent(intent: Intent?) {
        super.onNewIntent(intent)
        if (intent == null) return
        setIntent(intent)
        val code = intent.getStringExtra(EXTRA_PRODUCTION_RECOVERY_CODE)?.trim()
        intent.removeExtra(EXTRA_PRODUCTION_RECOVERY_CODE)
        if (!code.isNullOrBlank()) runProductionRecovery(code)
    }

'''
if "override fun onNewIntent(intent: Intent?)" not in text:
    if onnew_anchor not in text:
        raise SystemExit("MainActivity.kt: onStart no encontrado")
    text = text.replace(onnew_anchor, onnew + onnew_anchor, 1)

function_anchor = '    private suspend fun verifyAndCompleteEnrollment(prefs: Prefs, server: String): Boolean {\n'
function = '''    private fun runProductionRecovery(recoveryCode: String) {
        if (!DeviceActions.isDeviceOwner(this) || !DeviceActions.isAdmin(this)) {
            android.widget.Toast.makeText(this, "Recuperación rechazada: Device Owner o administrador Android no están activos.", android.widget.Toast.LENGTH_LONG).show()
            return
        }

        com.google.firebase.messaging.FirebaseMessaging.getInstance().token
            .addOnSuccessListener { fcmToken ->
                lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val androidId = Settings.Secure.getString(contentResolver, Settings.Secure.ANDROID_ID)
                            ?: error("Android ID no disponible")
                        require(androidId.isNotBlank() && androidId != "unknown") { "Android ID no válido" }
                        val request = com.credixcel.control.network.ProductionRecoveryRequest(
                            recoveryCode = recoveryCode,
                            androidId = androidId,
                            deviceName = listOf(android.os.Build.MANUFACTURER, android.os.Build.MODEL).joinToString(" "),
                            fcmToken = fcmToken,
                            deviceOwner = true,
                            adminActive = true
                        )
                        val result = buildApi(DEFAULT_SERVER).claimProductionRecovery(request)
                        require(result.recovered && result.enrollmentComplete) {
                            "El servidor no confirmó la migración del equipo."
                        }

                        // This privileged setter is used only after the server validates the one-time code.
                        prefs.setServerUrlForRecovery(DEFAULT_SERVER)
                        prefs.deviceId = result.deviceId
                        prefs.token = result.deviceToken
                        prefs.fcmToken = fcmToken
                        prefs.enrollmentSetupLocked = true

                        withContext(Dispatchers.Main) {
                            setEnrollmentLauncherVisible(false)
                            android.widget.Toast.makeText(
                                this@MainActivity,
                                "CREDIXCEL: Xiaomi migrado al panel principal y enrolamiento confirmado.",
                                android.widget.Toast.LENGTH_LONG
                            ).show()
                        }
                    } catch (error: Exception) {
                        withContext(Dispatchers.Main) {
                            android.widget.Toast.makeText(
                                this@MainActivity,
                                "No se completó la recuperación: " + (error.localizedMessage ?: error.javaClass.simpleName),
                                android.widget.Toast.LENGTH_LONG
                            ).show()
                        }
                    }
                }
            }
            .addOnFailureListener { error ->
                android.widget.Toast.makeText(
                    this,
                    "No se pudo obtener el token Firebase: " + (error.localizedMessage ?: error.javaClass.simpleName),
                    android.widget.Toast.LENGTH_LONG
                ).show()
            }
    }

'''
if "private fun runProductionRecovery" not in text:
    if function_anchor not in text:
        raise SystemExit("MainActivity.kt: no se encontró verifyAndCompleteEnrollment")
    text = text.replace(function_anchor, function + function_anchor, 1)
main.write_text(text, encoding="utf-8")

print("PASS: recovery flow added; locked setup remains protected and server changes only after one-time production authorization.")
