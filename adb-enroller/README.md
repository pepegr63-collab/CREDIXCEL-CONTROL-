# CREDIXCEL ADB Enroller

Android companion application for the CREDIXCEL administrative enrollment workflow.

## Current test target
- Companion: Oppo Reno 10 5G (Android 11+)
- Target: Cloud Mobile Stratus C8 / Motorola G15 (Android 15)
- Package: `com.credixcel.adbenroller`
- Version: `0.4.1` (versionCode 10; development build)

## Operator steps
1. Inicia sesión con la cuenta administradora del panel principal.
2. En el teléfono objetivo, activa Opciones de desarrollador > Depuración inalámbrica y abre **Emparejar dispositivo con código**.
3. Introduce IP, puerto de emparejamiento, PIN de seis dígitos y el puerto de depuración independiente.
4. Empareja y conecta. La app lee modelo, versión de Android, paquete CREDIXCEL instalado y Device Owner actual.
5. Selecciona el APK CREDIXCEL Control 1.4.1. El helper valida paquete, versionCode 42 y SHA-256 del certificado antes de transferirlo.
6. Revisa el equipo y confirma expresamente la operación Device Owner.
7. Tras verificar Device Owner, el helper crea un nuevo registro mediante la API del panel principal y muestra el código de enrolamiento. Introduce ese código en CREDIXCEL Control para registrar el token del equipo.

## Important
- This is a development build for controlled testing, not approved for production enrollment yet. The APK installation step validates package, version, signing certificate and SHA-256 before transferring in 48 KiB chunks.
- No automatic factory reset is performed.
- The target must satisfy Android's Device Owner provisioning requirements. A configured device with another owner or account state may be rejected by Android.
- ADB pairing and ADB traffic stay on the local Wi-Fi network. The main panel API uses HTTPS and an administrator bearer token; the ADB PIN is never sent to the panel.
- Do not expose ADB ports to the internet.
- The companion's ADB private key is encrypted using an AES key stored in Android Keystore.
- If the command fails, stop and inspect the error. Do not repeat the operation blindly or factory-reset a test phone without a recovery plan.

## Build
The repository workflow `.github/workflows/adb-enroller-build.yml` builds the debug APK and uploads it as a GitHub Actions artifact.
