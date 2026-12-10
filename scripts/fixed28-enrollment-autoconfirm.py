#!/usr/bin/env python3
"""Make the existing 1.4.9 server enrollment handshake retry-safe on app start and FCM rotation."""
from pathlib import Path
import sys

root = Path(sys.argv[1])
main_file = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
service_file = root / "android/app/src/main/java/com/credixcel/control/messaging/CredixcelMessagingService.kt"
gradle_file = root / "android/app/build.gradle.kts"

main = main_file.read_text(encoding="utf-8")
old_startup = '''                    kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.IO).launch {
                        runCatching {
                            buildApi(prefs.serverUrl).registerFcmToken(
                                com.credixcel.control.network.FcmTokenRequest(id, deviceToken, token)
                            )
                        }
                    }'''
new_startup = '''                    // Retry the complete server handshake whenever the managed app starts.
                    // The helper verifies Device Owner/admin, registers FCM, then confirms enrollment.
                    kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.IO).launch {
                        runCatching { confirmServerEnrollment(prefs, prefs.serverUrl) }
                    }'''
if old_startup in main:
    main = main.replace(old_startup, new_startup, 1)
elif "Retry the complete server handshake whenever the managed app starts." not in main:
    raise SystemExit("No se encontró el registro FCM de arranque esperado; se cancela sin modificar.")

main_file.write_text(main, encoding="utf-8")

service = service_file.read_text(encoding="utf-8")
old_register = '''    private fun registerToken(prefs: Prefs, fcmToken: String) {
        val id = prefs.deviceId ?: return
        val deviceToken = prefs.token ?: return
        ioScope.launch { runCatching { api(prefs.serverUrl).registerFcmToken(FcmTokenRequest(id, deviceToken, fcmToken)) } }
    }'''
new_register = '''    private fun registerToken(prefs: Prefs, fcmToken: String) {
        val id = prefs.deviceId ?: return
        val deviceToken = prefs.token ?: return
        ioScope.launch {
            runCatching {
                val serviceApi = api(prefs.serverUrl)
                val registered = serviceApi.registerFcmToken(FcmTokenRequest(id, deviceToken, fcmToken))
                // Token rotation also retries the idempotent enrollment confirmation.
                if (registered["registered"] == true &&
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
if old_register in service:
    service = service.replace(old_register, new_register, 1)
elif "Token rotation also retries the idempotent enrollment confirmation." not in service:
    raise SystemExit("No se encontró registerToken esperado; se cancela sin modificar.")
service_file.write_text(service, encoding="utf-8")

gradle = gradle_file.read_text(encoding="utf-8")
if 'versionName = "1.4.9"' in gradle and "versionCode = 48" in gradle:
    gradle = gradle.replace("versionCode = 48", "versionCode = 49", 1)
    gradle = gradle.replace('versionName = "1.4.9"', 'versionName = "1.4.9-r1"', 1)
elif not ('versionName = "1.4.9-r1"' in gradle and "versionCode = 49" in gradle):
    raise SystemExit("La base no es exactamente 1.4.9/code 48; no se cambia la versión.")
gradle_file.write_text(gradle, encoding="utf-8")

print("PASS: startup + FCM rotation retry enrollment; versionName=1.4.9-r1 versionCode=49")
