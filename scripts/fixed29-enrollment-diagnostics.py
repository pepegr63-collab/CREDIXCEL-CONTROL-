#!/usr/bin/env python3
from pathlib import Path
import sys

root = Path(sys.argv[1])
main_file = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
service_file = root / "android/app/src/main/java/com/credixcel/control/messaging/CredixcelMessagingService.kt"
gradle_file = root / "android/app/build.gradle.kts"

main = main_file.read_text(encoding="utf-8")
if "import android.util.Log" not in main:
    main = main.replace("import android.os.Bundle\n", "import android.os.Bundle\nimport android.util.Log\n", 1)
if "import retrofit2.HttpException" not in main:
    main = main.replace("import retrofit2.Retrofit\n", "import retrofit2.Retrofit\nimport retrofit2.HttpException\n", 1)
if 'private const val ENROLLMENT_LOG_TAG = "CREDIXCEL-ENROLLMENT"' not in main:
    main = main.replace(
        'private const val DEFAULT_SERVER = "https://credixcel-control-server.onrender.com"',
        'private const val DEFAULT_SERVER = "https://credixcel-control-server.onrender.com"\nprivate const val ENROLLMENT_LOG_TAG = "CREDIXCEL-ENROLLMENT"',
        1
    )
old = '''                    kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.IO).launch {
                        runCatching { confirmServerEnrollment(prefs, prefs.serverUrl) }
                    }'''
new = '''                    kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.IO).launch {
                        runCatching { confirmServerEnrollment(prefs, prefs.serverUrl) }
                            .onSuccess { Log.i(ENROLLMENT_LOG_TAG, "CONFIRMATION_SUCCESS: $it") }
                            .onFailure { error ->
                                val http = error as? HttpException
                                val body = runCatching { http?.response()?.errorBody()?.string() }.getOrNull()
                                Log.e(ENROLLMENT_LOG_TAG, "CONFIRMATION_FAILED: type=${error.javaClass.simpleName}; http=${http?.code() ?: "none"}; message=${error.message}; response=${body?.take(600) ?: "none"}")
                            }
                    }'''
if old in main:
    main = main.replace(old, new, 1)
elif "CONFIRMATION_FAILED:" not in main:
    raise SystemExit("No se encontró el bloque de reintento de arranque esperado.")
main = main.replace(
    "        if (!owner || !admin) {",
    '        Log.i(ENROLLMENT_LOG_TAG, "LOCAL_CHECK: deviceOwner=$owner; adminActive=$admin")\n        if (!owner || !admin) {',
    1
)
main = main.replace(
    "        val registered = api.registerFcmToken(",
    '        Log.i(ENROLLMENT_LOG_TAG, "STEP: registering FCM token (value omitted)")\n        val registered = api.registerFcmToken(',
    1
)
main = main.replace(
    '        if (registered["registered"] != true) {',
    '        Log.i(ENROLLMENT_LOG_TAG, "FCM_REGISTER_RESPONSE: registered=${registered["registered"]}")\n        if (registered["registered"] != true) {',
    1
)
main = main.replace(
    "        val completed = api.completeEnrollment(",
    '        Log.i(ENROLLMENT_LOG_TAG, "STEP: calling enrollment completion endpoint")\n        val completed = api.completeEnrollment(',
    1
)
main = main.replace(
    "        if (!completed.completed || !completed.enrollmentComplete) {",
    '        Log.i(ENROLLMENT_LOG_TAG, "ENROLLMENT_COMPLETE_RESPONSE: completed=${completed.completed}; enrollmentComplete=${completed.enrollmentComplete}")\n        if (!completed.completed || !completed.enrollmentComplete) {',
    1
)
main_file.write_text(main, encoding="utf-8")

service = service_file.read_text(encoding="utf-8")
if "import android.util.Log" not in service:
    service = service.replace("import android.content.Intent\n", "import android.content.Intent\nimport android.util.Log\n", 1)
if "import retrofit2.HttpException" not in service:
    service = service.replace("import retrofit2.Retrofit\n", "import retrofit2.Retrofit\nimport retrofit2.HttpException\n", 1)
old_service = '''                if (registered["registered"] == true &&
                    DeviceActions.isDeviceOwner(this@CredixcelMessagingService) &&
                    DeviceActions.isAdmin(this@CredixcelMessagingService)) {
                    serviceApi.completeEnrollment(
                        com.credixcel.control.network.EnrollmentCompleteRequest(
                            id, deviceToken, deviceOwner = true, adminActive = true
                        )
                    )
                }
            }
        }
    }'''
new_service = '''                val owner = DeviceActions.isDeviceOwner(this@CredixcelMessagingService)
                val admin = DeviceActions.isAdmin(this@CredixcelMessagingService)
                Log.i("CREDIXCEL-ENROLLMENT", "FCM_ROTATION_LOCAL_CHECK: registered=${registered["registered"]}; deviceOwner=$owner; adminActive=$admin")
                if (registered["registered"] == true && owner && admin) {
                    Log.i("CREDIXCEL-ENROLLMENT", "FCM_ROTATION_STEP: calling enrollment completion endpoint")
                    val completed = serviceApi.completeEnrollment(
                        com.credixcel.control.network.EnrollmentCompleteRequest(
                            id, deviceToken, deviceOwner = true, adminActive = true
                        )
                    )
                    Log.i("CREDIXCEL-ENROLLMENT", "FCM_ROTATION_RESPONSE: completed=${completed.completed}; enrollmentComplete=${completed.enrollmentComplete}")
                }
            }.onFailure { error ->
                val http = error as? HttpException
                val body = runCatching { http?.response()?.errorBody()?.string() }.getOrNull()
                Log.e("CREDIXCEL-ENROLLMENT", "FCM_ROTATION_FAILED: http=${http?.code() ?: "none"}; type=${error.javaClass.simpleName}; message=${error.message}; response=${body?.take(600) ?: "none"}")
            }
        }
    }'''
if old_service in service:
    service = service.replace(old_service, new_service, 1)
elif "FCM_ROTATION_FAILED:" not in service:
    raise SystemExit("No se encontró el bloque registerToken de fixed28.")
service_file.write_text(service, encoding="utf-8")

gradle = gradle_file.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r1"' in gradle and "versionCode = 49" in gradle:
    gradle = gradle.replace("versionCode = 49", "versionCode = 50", 1)
    gradle = gradle.replace('versionName = "1.4.9-r1"', 'versionName = "1.4.9-r2"', 1)
elif not ('versionName = "1.4.9-r2"' in gradle and "versionCode = 50" in gradle):
    raise SystemExit("La base no es exactamente 1.4.9-r1/code 49.")
gradle_file.write_text(gradle, encoding="utf-8")
print("PASS: enrollment diagnostics; versionName=1.4.9-r2 versionCode=50")
