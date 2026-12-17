#!/usr/bin/env python3
"""Enforce and verify Android Device Owner factory-reset restriction at startup, resume, and boot."""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    raise SystemExit("Uso: factory-reset-protection.py PROJECT_DIR")

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"
device_file = base / "device/DeviceActions.kt"
main_file = base / "MainActivity.kt"
boot_file = base / "boot/CredixcelBootReceiver.kt"
for p in (device_file, main_file, boot_file):
    if not p.is_file():
        raise SystemExit(f"No se encontró el archivo requerido: {p}")

device = device_file.read_text(encoding="utf-8")
old_policy = """    fun applyFactoryResetPolicy(context: Context, blocked: Boolean): Boolean {
        if (!isDeviceOwner(context)) return false
        return runCatching {
            val manager = dpm(context)
            if (blocked) {
                manager.addUserRestriction(admin(context), UserManager.DISALLOW_FACTORY_RESET)
            } else {
                manager.clearUserRestriction(admin(context), UserManager.DISALLOW_FACTORY_RESET)
            }
        }.isSuccess
    }"""
new_policy = """    fun applyFactoryResetPolicy(context: Context, blocked: Boolean): Boolean {
        if (!isDeviceOwner(context)) return false
        return runCatching {
            val manager = dpm(context)
            val component = admin(context)
            if (blocked) {
                manager.addUserRestriction(component, UserManager.DISALLOW_FACTORY_RESET)
            } else {
                manager.clearUserRestriction(component, UserManager.DISALLOW_FACTORY_RESET)
            }
            val adminPolicy = manager.getUserRestrictions(component)
                .getBoolean(UserManager.DISALLOW_FACTORY_RESET, false)
            val effectivePolicy = context.getSystemService(UserManager::class.java)
                .hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)
            val verified = adminPolicy == blocked && effectivePolicy == blocked
            android.util.Log.i(
                "CredixcelFactoryReset",
                "policyWrite blocked=$blocked adminPolicy=$adminPolicy effectivePolicy=$effectivePolicy verified=$verified"
            )
            verified
        }.getOrElse { error ->
            android.util.Log.e("CredixcelFactoryReset", "factory reset policy write/readback failed", error)
            false
        }
    }

    /** Reassert the customer factory-reset restriction independently of financing lock state. */
    fun ensureFactoryResetBlocked(context: Context, reason: String): Boolean {
        if (!isDeviceOwner(context)) {
            android.util.Log.w("CredixcelFactoryReset", "skip reason=$reason: Device Owner not active")
            return false
        }
        val verified = applyFactoryResetPolicy(context, true)
        android.util.Log.i("CredixcelFactoryReset", "ensure reason=$reason verified=$verified")
        return verified
    }"""
if old_policy in device:
    device = device.replace(old_policy, new_policy, 1)
elif new_policy not in device:
    raise SystemExit("No se encontró applyFactoryResetPolicy original; no se aplicó un cambio ambiguo.")
if "fun ensureFactoryResetBlocked(context: Context, reason: String): Boolean" not in device:
    raise SystemExit("No quedó instalada la función de reaplicación/verificación.")
if "manager.getUserRestrictions(component)" not in device or "hasUserRestriction(UserManager.DISALLOW_FACTORY_RESET)" not in device:
    raise SystemExit("Falta la verificación de política por administrador y efectiva.")

# Normalize the release method regardless of whether the base source is r9 or r10.
release_start = device.find("fun releaseFinancingProtection(context: Context): Boolean")
if release_start < 0:
    raise SystemExit("No se encontró releaseFinancingProtection.")
release_end = device.find("\\n    }", release_start)
if release_end < 0:
    raise SystemExit("No se pudo delimitar releaseFinancingProtection.")
release_body = device[release_start:release_end]
if "applyFactoryResetPolicy(context, false)" in release_body:
    release_body = release_body.replace(
        "applyFactoryResetPolicy(context, false)",
        'ensureFactoryResetBlocked(context, "AUTHENTICATED_UNLOCK")',
        1
    )
elif "applyFactoryResetPolicy(context, true)" in release_body:
    release_body = release_body.replace(
        "applyFactoryResetPolicy(context, true)",
        'ensureFactoryResetBlocked(context, "AUTHENTICATED_UNLOCK")',
        1
    )
elif 'ensureFactoryResetBlocked(context, "AUTHENTICATED_UNLOCK")' not in release_body:
    raise SystemExit("releaseFinancingProtection no contiene una llamada reconocida a la política de restablecimiento.")
device = device[:release_start] + release_body + device[release_end:]

main = main_file.read_text(encoding="utf-8")
marker = """        if (!::prefs.isInitialized) return
        // Restore the last locally authorized restriction immediately."""
replacement = """        if (!::prefs.isInitialized) return
        // Factory reset protection is independent of lock/unlock and server connectivity.
        // Reassert it whenever the enrolled Device Owner app returns to the foreground.
        if (DeviceActions.isDeviceOwner(this)) {
            val resetBlocked = DeviceActions.ensureFactoryResetBlocked(this, "MAIN_ON_RESUME")
            if (!resetBlocked) Log.e("CredixcelFactoryReset", "MAIN_ON_RESUME: Android did not confirm DISALLOW_FACTORY_RESET")
        }
        // Restore the last locally authorized restriction immediately."""
if marker in main:
    main = main.replace(marker, replacement, 1)
elif "DeviceActions.ensureFactoryResetBlocked(this, \"MAIN_ON_RESUME\")" not in main:
    raise SystemExit("No se encontró el punto seguro de inserción en MainActivity.onResume.")

boot = boot_file.read_text(encoding="utf-8")
marker = """        val action = intent.action ?: return

        if (action == Intent.ACTION_LOCKED_BOOT_COMPLETED) {"""
replacement = """        val action = intent.action ?: return

        // Device Owner policy is reasserted during every boot phase; this is local and needs no network.
        if (com.credixcel.control.device.DeviceActions.isDeviceOwner(context)) {
            com.credixcel.control.device.DeviceActions.ensureFactoryResetBlocked(context, "BOOT:$action")
        }

        if (action == Intent.ACTION_LOCKED_BOOT_COMPLETED) {"""
if marker in boot:
    boot = boot.replace(marker, replacement, 1)
elif 'ensureFactoryResetBlocked(context, "BOOT:$action")' not in boot:
    raise SystemExit("No se encontró el punto seguro de inserción en CredixcelBootReceiver.")

device_file.write_text(device, encoding="utf-8")
main_file.write_text(main, encoding="utf-8")
boot_file.write_text(boot, encoding="utf-8")

# Static guards: require reapplication and readback at all three lifecycle points.
assert 'ensureFactoryResetBlocked(this, "MAIN_ON_RESUME")' in main
assert 'ensureFactoryResetBlocked(context, "BOOT:$action")' in boot
assert 'ensureFactoryResetBlocked(context, "AUTHENTICATED_UNLOCK")' in device
assert 'applyFactoryResetPolicy(context, false)' not in device[device.index("fun releaseFinancingProtection"):device.index("\n    }", device.index("fun releaseFinancingProtection"))]
print("PASS: factory-reset restriction is written and read back from DPM + UserManager.")
print("PASS: restriction is reasserted on MainActivity resume, every boot broadcast, and normal unlock.")
print("PASS: ordinary unlock does not clear DISALLOW_FACTORY_RESET.")
