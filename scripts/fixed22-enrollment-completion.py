#!/usr/bin/env python3
from pathlib import Path
import sys
root = Path(sys.argv[1])
api_file = root / "android/app/src/main/java/com/credixcel/control/network/Api.kt"
main_file = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
api = api_file.read_text()
if "data class EnrollmentCompleteRequest" not in api:
    marker = "interface CredixcelApi {"
    if marker not in api: raise SystemExit("No se encontró CredixcelApi")
    dtos = """@Serializable
data class EnrollmentCompleteRequest(
    val deviceId: String,
    val deviceToken: String,
    val deviceOwner: Boolean,
    val adminActive: Boolean
)
@Serializable
data class EnrollmentCompleteResponse(
    val completed: Boolean,
    val enrollmentComplete: Boolean,
    val completedAt: String? = null
)
"""
    api = api.replace(marker, dtos + marker, 1)
if '"/api/device/enrollment/complete"' not in api:
    marker = '    @POST("/api/device/fcm-token")'
    endpoint = '''    @POST("/api/device/enrollment/complete")
    suspend fun completeEnrollment(@Body body: EnrollmentCompleteRequest): EnrollmentCompleteResponse

'''
    if marker not in api: raise SystemExit("No se encontró endpoint fcm-token")
    api = api.replace(marker, endpoint + marker, 1)
api_file.write_text(api)
main = main_file.read_text()
if "confirmServerEnrollment" not in main:
    main = main.replace(
        "import java.net.URL\n",
        "import java.net.URL\nimport kotlin.coroutines.resume\nimport kotlin.coroutines.resumeWithException\nimport kotlinx.coroutines.suspendCancellableCoroutine\n",
        1
    )
    helper = '''
    /**
     * Server confirmation requires Device Owner, active device-admin and registered FCM.
     */
    private suspend fun confirmServerEnrollment(prefs: Prefs, server: String): String {
        val owner = DeviceActions.isDeviceOwner(this)
        val admin = DeviceActions.isAdmin(this)
        if (!owner || !admin) {
            throw IllegalStateException(
                "Confirmación pendiente: Device Owner=" + owner + ", administrador=" + admin
            )
        }
        val id = prefs.deviceId ?: throw IllegalStateException("Falta el ID del dispositivo.")
        val deviceToken = prefs.token ?: throw IllegalStateException("Falta el token del dispositivo.")
        val fcmToken = suspendCancellableCoroutine<String> { continuation ->
            com.google.firebase.messaging.FirebaseMessaging.getInstance().token
                .addOnSuccessListener { token ->
                    if (continuation.isActive) continuation.resume(token)
                }
                .addOnFailureListener { error ->
                    if (continuation.isActive) continuation.resumeWithException(error)
                }
        }
        if (fcmToken.isBlank()) throw IllegalStateException("Firebase no entregó un token FCM válido.")
        prefs.fcmToken = fcmToken
        val api = buildApi(server)
        val registered = api.registerFcmToken(
            com.credixcel.control.network.FcmTokenRequest(id, deviceToken, fcmToken)
        )
        if (registered["registered"] != true) {
            throw IllegalStateException("El servidor no confirmó el registro del token FCM.")
        }
        val completed = api.completeEnrollment(
            com.credixcel.control.network.EnrollmentCompleteRequest(
                id, deviceToken, deviceOwner = true, adminActive = true
            )
        )
        if (!completed.completed || !completed.enrollmentComplete) {
            throw IllegalStateException("El servidor no confirmó el enrolamiento.")
        }
        return "Enrolamiento confirmado por el servidor y Device Owner verificado."
    }

'''
    marker = "    private suspend fun registerCurrentFcmToken(prefs: Prefs, server: String) {"
    if marker not in main: raise SystemExit("No se encontró registerCurrentFcmToken")
    main = main.replace(marker, helper + marker, 1)
old = '''                                    registerCurrentFcmToken(prefs, server)
                                    hasCredentials = true
                                    lastStatus = response.status
                                    prefs.lastDeviceStatus = response.status
                                    contractStatus = "Pendiente de consulta"
                                    info = "Enrolamiento completado. Sincroniza para recibir el estado autenticado del dispositivo y del contrato."'''
new = '''                                    hasCredentials = true
                                    lastStatus = response.status
                                    prefs.lastDeviceStatus = response.status
                                    contractStatus = "Pendiente de consulta"
                                    info = confirmServerEnrollment(prefs, server)'''
if old in main:
    main = main.replace(old, new, 1)
elif "info = confirmServerEnrollment(prefs, server)" not in main:
    raise SystemExit("No se encontró bloque de finalización de enrolamiento")
old_sync = '''                                    registerCurrentFcmToken(prefs, server)
                                    val state = buildApi(server).sync('''
new_sync = '''                                    // Reintenta la confirmación si una respuesta anterior se perdió.
                                    confirmServerEnrollment(prefs, server)
                                    val state = buildApi(server).sync('''
if old_sync in main:
    main = main.replace(old_sync, new_sync, 1)
elif "confirmServerEnrollment(prefs, server)\n                                    val state" not in main:
    raise SystemExit("No se encontró bloque de sincronización")
main_file.write_text(main)
print("PASS: endpoint enrollment/complete integrado; FCM y Device Owner confirmados en servidor.")
