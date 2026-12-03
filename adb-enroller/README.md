# CREDIXCEL ADB Enroller

Android companion application for the CREDIXCEL administrative enrollment workflow.

## Current test target
- Companion: Oppo Reno 10 5G (Android 11+)
- Target: Cloud Mobile Stratus C8 / Motorola G15 (Android 15)
- Package: `com.credixcel.adbenroller`
- Version: `0.4.1` (versionCode 7; development build)

## Operator steps
1. Open the admin panel and select **Preparar ADB** for the intended device.
2. Copy the one-time session ID and token into this app. The session expires after 15 minutes.
3. On the target, enable Developer options > Wireless debugging. Open **Pair device with pairing code**.
4. Enter the target IP, the pairing port and six-digit PIN shown by that dialog. Enter the separate debugging port shown on the Wireless debugging main screen.
5. Pair and connect. The app reads the target model, Android release, installed CREDIXCEL package and current Device Owner state.
6. Download the validated CREDIXCEL Control 1.4.1 APK to the companion phone and select it in this app. The helper checks package name, versionCode 42, and the known 1.4.1 signing-certificate SHA-256 before transfer.
7. Review the target and explicitly confirm the Device Owner operation. The helper verifies dpm list-owners after the command and reports progress to the panel.

## Important
- This is a development build for controlled testing, not approved for production enrollment yet. The APK installation step validates package, version, signing certificate and SHA-256 before transferring in 48 KiB chunks.
- No automatic factory reset is performed.
- The target must satisfy Android's Device Owner provisioning requirements. A configured device with another owner or account state may be rejected by Android.
- ADB pairing and ADB traffic stay on the local Wi-Fi network. The panel API uses HTTPS and a short-lived bearer token; the PIN is never sent to the panel.
- Do not expose ADB ports to the internet.
- The companion's ADB private key is encrypted using an AES key stored in Android Keystore.
- If the command fails, stop and inspect the error. Do not repeat the operation blindly or factory-reset a test phone without a recovery plan.

## Build
The repository workflow `.github/workflows/adb-enroller-build.yml` builds the debug APK and uploads it as a GitHub Actions artifact.
