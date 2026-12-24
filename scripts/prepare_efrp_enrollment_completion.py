#!/usr/bin/env python3
"""Make FCM registration and server enrollment completion a strict prerequisite for EFRP."""
from pathlib import Path

root = Path("buildsrc/CREDIXCEL-Control/android/app/src/main/java/com/credixcel/control")
fcm_file = root / "fcm/FcmTokenRegistrar.kt"
api_file = root / "network/Api.kt"
main_file = root / "MainActivity.kt"
for path in (fcm_file, api_file, main_file):
    if not path.is_file():
        raise SystemExit("EFRP_ENROLLMENT_FAIL: missing " + str(path))

fcm = fcm_file.read_text(encoding="utf-8")
api = api_file.read_text(encoding="utf-8")
main = main_file.read_text(encoding="utf-8")

old_register = """    fun register(context: Context, prefs: Prefs) {
        FirebaseMessaging.getInstance().token.addOnSuccessListener { token ->
            Thread { postToken(context.applicationContext, prefs, token) }.start()
        }
    }"""
new_register = """    fun register(context: Context, prefs: Prefs) {
        FirebaseMessaging.getInstance().token.addOnSuccessListener { token ->
            Thread { postToken(context.applicationContext, prefs, token) }.start()
        }
    }

    suspend fun registerAndWait(context: Context, prefs: Prefs): Boolean =
        suspendCoroutine { continuation ->
            FirebaseMessaging.getInstance().token
                .addOnSuccessListener { token ->
                    Thread {
                        val ok = postToken(context.applicationContext, prefs, token)
                        continuation.resume(ok)
                    }.start()
                }
                .addOnFailureListener { continuation.resume(false) }
        }"""
if "suspend fun registerAndWait" not in fcm:
    if old_register not in fcm:
        raise SystemExit("EFRP_ENROLLMENT_FAIL: FCM register anchor missing")
    fcm = fcm.replace(old_register, new_register, 1)

if "import kotlin.coroutines.resume" not in fcm:
    fcm = fcm.replace("import java.net.URL\n", "import java.net.URL\nimport kotlin.coroutines.resume\nimport kotlin.coroutines.suspendCoroutine\n", 1)

fcm = fcm.replace(
    "private fun postToken(context: Context, prefs: Prefs, fcmToken: String) {",
    "private fun postToken(context: Context, prefs: Prefs, fcmToken: String): Boolean {",
    1
)
fcm = fcm.replace("val deviceId = prefs.deviceId ?: return", "val deviceId = prefs.deviceId ?: return false", 1)
fcm = fcm.replace("val deviceToken = prefs.token ?: return", "val deviceToken = prefs.token ?: return false", 1)
fcm = fcm.replace("if (!base.startsWith(\"https://\")) return", "if (!base.startsWith(\"https://\")) return false", 1)
fcm = fcm.replace(
    "            connection.responseCode\n        } catch (_: Exception) {\n            // Token registration is retried the next time the app starts.\n        } finally {",
    "            connection.responseCode in 200..299\n        } catch (_: Exception) {\n            false\n        } finally {",
    1
)
# Kotlin requires every branch of the Boolean-returning try expression to return a Boolean.
# Keep this explicit fallback even if the response-code replacement above changes.
fcm = fcm.replace(
    "// Token registration is retried the next time the app starts.",
    "// Token registration is retried the next time the app starts.\n            false",
    1
)
if "catch (_: Exception) {\n            // Token registration is retried the next time the app starts.\n            false" not in fcm:
    raise SystemExit("EFRP_ENROLLMENT_FAIL: FCM exception path does not return false")

if "private fun postToken(context: Context, prefs: Prefs, fcmToken: String): Boolean" not in fcm:
    raise SystemExit("EFRP_ENROLLMENT_FAIL: FCM postToken not converted to Boolean")

if "data class EnrollmentCompleteRequest" not in api:
    api = api.replace(
        "@Serializable data class EfrpConfigRequest",
        "@Serializable data class EnrollmentCompleteRequest(val deviceId: String, val deviceToken: String, val deviceOwner: Boolean, val adminActive: Boolean)\n@Serializable data class EnrollmentCompleteResponse(val completed: Boolean = false, val enrollmentComplete: Boolean = false, val completedAt: String? = null, val error: String? = null)\n@Serializable data class EfrpConfigRequest",
        1
    )
if "suspend fun completeEnrollment(" not in api:
    api = api.replace(
        '    @POST("/api/device/efrp/config")',
        '    @POST("/api/device/enrollment/complete") suspend fun completeEnrollment(@Body body: EnrollmentCompleteRequest): EnrollmentCompleteResponse\n    @POST("/api/device/efrp/config")',
        1
    )
if "import com.credixcel.control.network.EnrollmentCompleteRequest" not in main:
    main = main.replace(
        "import com.credixcel.control.network.EfrpConfigRequest",
        "import com.credixcel.control.network.EfrpConfigRequest\nimport com.credixcel.control.network.EnrollmentCompleteRequest",
        1
    )

old_call = "                                    FcmTokenRegistrar.register(this@MainActivity, prefs)\n"
new_call = """                                    // Register FCM synchronously; the server only completes enrollment after it is stored.
                                    val fcmRegistered = FcmTokenRegistrar.registerAndWait(this@MainActivity, prefs)
                                    if (!fcmRegistered) error("El servidor no confirmó el registro FCM; EFRP no se solicitará.")
                                    val ownerConfirmed = DeviceActions.isDeviceOwner(this@MainActivity)
                                    val adminConfirmed = DeviceActions.isAdmin(this@MainActivity)
                                    if (!ownerConfirmed || !adminConfirmed) {
                                        error("El equipo no confirmó Device Owner y administrador Android activos.")
                                    }
                                    val enrollment = buildApi(server).completeEnrollment(
                                        EnrollmentCompleteRequest(response.deviceId, response.deviceToken, ownerConfirmed, adminConfirmed)
                                    )
                                    if (!enrollment.completed || !enrollment.enrollmentComplete) {
                                        error("El servidor no confirmó el enrolamiento completo.")
                                    }
"""
if "registerAndWait(this@MainActivity, prefs)" not in main:
    if old_call not in main:
        raise SystemExit("EFRP_ENROLLMENT_FAIL: enrollment FCM call anchor missing")
    main = main.replace(old_call, new_call, 1)

# Ensure EFRP is requested only after the explicit completion acknowledgement.
if main.index("completeEnrollment(") > main.index("EFRP_ENROLLMENT_POLICY_APPLIED"):
    raise SystemExit("EFRP_ENROLLMENT_FAIL: completion must precede EFRP")
if "DeviceActions.isDeviceOwner(this@MainActivity)" not in main or "DeviceActions.isAdmin(this@MainActivity)" not in main:
    raise SystemExit("EFRP_ENROLLMENT_FAIL: Android owner/admin checks missing")

fcm_file.write_text(fcm, encoding="utf-8")
api_file.write_text(api, encoding="utf-8")
main_file.write_text(main, encoding="utf-8")

# Re-read and assert the exact source contract after writing.
fcm_check = fcm_file.read_text(encoding="utf-8")
api_check = api_file.read_text(encoding="utf-8")
main_check = main_file.read_text(encoding="utf-8")
checks = {
    "fcm_waits_for_server_2xx": "suspend fun registerAndWait" in fcm_check and "connection.responseCode in 200..299" in fcm_check,
    "completion_api_model": "data class EnrollmentCompleteRequest" in api_check and "data class EnrollmentCompleteResponse" in api_check,
    "completion_api_route": '"/api/device/enrollment/complete"' in api_check,
    "fcm_before_completion": main_check.index("registerAndWait(this@MainActivity, prefs)") < main_check.index("completeEnrollment("),
    "owner_and_admin_checked": "DeviceActions.isDeviceOwner(this@MainActivity)" in main_check and "DeviceActions.isAdmin(this@MainActivity)" in main_check,
    "completion_before_efrp": main_check.index("completeEnrollment(") < main_check.index("EFRP_ENROLLMENT_POLICY_APPLIED"),
    "completion_response_checked": "enrollment.completed && !enrollment.enrollmentComplete" not in main_check and "if (!enrollment.completed || !enrollment.enrollmentComplete)" in main_check,
}
for name, ok in checks.items():
    print("EFRP_ENROLLMENT_" + name.upper() + "=" + ("PASS" if ok else "FAIL"))
if not all(checks.values()):
    raise SystemExit("EFRP_ENROLLMENT_FAIL: validation failed")
print("EFRP_ENROLLMENT_RESULT=PASS")
