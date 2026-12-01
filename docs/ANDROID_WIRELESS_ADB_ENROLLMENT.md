# CREDIXCEL Wireless ADB Enrollment (Android companion)

## Status
Design and implementation branch: `feature/android-wireless-adb-enrollment`.
Baseline: `fix/1.4.1-locktask-home-decoupling`.
This work must not deploy to the production Render service or modify `main`.

## Goal
Allow an authorized operator to use an Android companion phone (initially Oppo Reno 10 5G) to provision a nearby target phone (initially Cloud Mobile Stratus C8) over Android Wireless Debugging, without Bugjaeger or a PC.

## Architecture
- **Admin web panel / existing Node API:** creates a short-lived enrollment session, authorizes one target, displays progress, and stores an audit trail.
- **Android companion app (new standalone app):** runs on the operator's phone, pairs/connects to the target using Android Wireless Debugging ADB TLS, downloads the approved APK over HTTPS, installs it, executes the one-time Device Owner provisioning command, and reports structured results.
- **Target phone:** must have Developer Options and Wireless Debugging enabled, be on the same trusted LAN, and be in a factory-reset / unprovisioned state compatible with Device Owner provisioning.
- **Existing CREDIXCEL app:** remains unchanged in this phase. The helper is not the DPC and does not become Device Owner.

## Operator flow
1. Create or select a device record in the admin panel and create a one-time enrollment session.
2. On the target, enable Developer Options > Wireless debugging and open **Pair device with pairing code**.
3. In the companion app, enter the target's pairing IP/port and temporary six-digit pairing code. Pairing is performed using the ADB TLS pairing protocol. Pairing port and post-pairing connection port are distinct; the app must not assume they are the same.
4. Connect to the target's ADB TLS endpoint and verify model, Android release, and serial/transport identity before making changes.
5. Select the previously downloaded CREDIXCEL 1.4.1 APK from local storage, verify its package name, version and SHA-256, transfer it over the paired ADB connection, install it, and verify the package path.
6. Show a final confirmation naming the target device and explain that setting Device Owner requires a fresh/unprovisioned device. Only after explicit operator confirmation, run:
   `dpm set-device-owner --user 0 com.credixcel.control/.device.CredixcelDeviceAdminReceiver`
7. Verify using `dpm list-owners` and package/device-policy checks. Report success or the exact failure to the panel. Never report success from command submission alone.

## Security requirements
- Never expose ADB ports on the public internet. ADB traffic stays between the companion and target on the local network.
- Panel session tokens are one-time, short-lived, scoped to a single device record, and never contain the Android pairing PIN.
- Require HTTPS for panel API and APK delivery.
- Do not persist pairing PINs. Do not log PINs, ADB private keys, bearer tokens, or full APK URLs containing credentials.
- Encrypt the companion's ADB private key using an AES key held by Android Keystore; keep only the public certificate in private app storage.
- Require a human confirmation immediately before `dpm set-device-owner`.
- Restrict the helper to a small allowlist of provisioning commands; do not provide an arbitrary remote shell endpoint from the panel.
- Audit operator, target record, target-reported model/version, APK hash/version, command outcome, and timestamps.
- Disconnect the ADB session after completion or cancellation.

## Compatibility and limitations
- Android Wireless Debugging pairing is available on Android 11/API 30 and later. Earlier Android versions require a separately designed, explicitly authorized transport; do not silently fall back to unauthenticated TCP ADB.
- OEM Settings labels, pairing behavior, and network discovery vary. Initial validation is limited to the Oppo Reno 10 5G as companion and Cloud Mobile Stratus C8 as target.
- A normal installed app cannot silently become Device Owner on an already configured phone. Device Owner provisioning is generally restricted to initial setup / factory-reset state. If Android rejects `set-device-owner`, stop and show the error; never attempt to bypass the platform restriction.
- The helper must not wipe/reset the target.
- The helper is a new app and needs its own package ID, signing identity, build workflow, and APK release. It must not share or replace the CREDIXCEL DPC signing identity.

## Delivery phases
1. Add panel-side enrollment-session APIs, state model, and audit records.
2. Add a panel UI to create/cancel sessions and display companion progress.
3. Build the Android companion with ADB TLS pairing/connect, target identity checks, APK hash verification, installation, and the explicit Device Owner step.
4. Add automated tests and GitHub Actions build/signature checks for the helper.
5. Validate end-to-end on the two named test phones. Keep production Render and `main` untouched until separately approved.

## Acceptance criteria
- A session cannot be reused, used for another device record, or used after expiry.
- Pairing failure, network loss, APK hash mismatch, install failure, and Device Owner rejection are surfaced as failures.
- The app verifies Device Owner state from target output before reporting success.
- The target remains recoverable if any step fails before Device Owner is established.
- Existing CREDIXCEL 1.4.1 lock/release behavior remains unchanged.
