#!/usr/bin/env python3
"""Keep Android Settings factory reset disabled after normal authenticated unlocks."""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    raise SystemExit("Uso: factory-reset-protection.py PROJECT_DIR")

root = Path(sys.argv[1])
device_file = root / "android/app/src/main/java/com/credixcel/control/device/DeviceActions.kt"
if not device_file.is_file():
    raise SystemExit("No se encontró DeviceActions.kt")

source = device_file.read_text(encoding="utf-8")
old = """    /** Remove financing restrictions only after the server confirms device ACTIVE and contract ACTIVE. */
    fun releaseFinancingProtection(context: Context): Boolean {
        if (!isDeviceOwner(context)) return false
        val uninstall = applyUninstallPolicy(context, false)
        val reset = applyFactoryResetPolicy(context, false)
        val safeBoot = applySafeBootPolicy(context, false)
        return uninstall && reset && safeBoot
    }"""
new = """    /** Release ordinary financing restrictions after authenticated UNLOCK, but never allow a customer factory reset. */
    fun releaseFinancingProtection(context: Context): Boolean {
        if (!isDeviceOwner(context)) return false
        val uninstall = applyUninstallPolicy(context, false)
        // DISALLOW_FACTORY_RESET remains active even while the device is ACTIVE/unlocked.
        // Only a separately authenticated administrator reset-authorization flow may lift it.
        val reset = applyFactoryResetPolicy(context, true)
        val safeBoot = applySafeBootPolicy(context, false)
        return uninstall && reset && safeBoot
    }"""

if old in source:
    source = source.replace(old, new, 1)
elif new not in source:
    raise SystemExit("No se encontró exactamente releaseFinancingProtection; no se aplicó un cambio ambiguo.")

start = source.find("fun releaseFinancingProtection(context: Context): Boolean")
if start < 0:
    raise SystemExit("No se encontró releaseFinancingProtection para validar.")
end = source.find("\n    }", start)
body = source[start:end]
checks = {
    "factory reset remains blocked on authenticated unlock": "applyFactoryResetPolicy(context, true)" in body,
    "unlock does not clear factory reset restriction": "applyFactoryResetPolicy(context, false)" not in body,
    "normal unlock still releases uninstall policy": "applyUninstallPolicy(context, false)" in body,
    "normal unlock still releases safe boot policy": "applySafeBootPolicy(context, false)" in body,
    "factory reset policy uses Android Device Owner restriction": "UserManager.DISALLOW_FACTORY_RESET" in source and "manager.addUserRestriction(admin(context), UserManager.DISALLOW_FACTORY_RESET)" in source,
}
failed = [name for name, ok in checks.items() if not ok]
if failed:
    raise SystemExit("Falló la validación: " + ", ".join(failed))

main_file = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
if not main_file.is_file():
    raise SystemExit("No se encontró MainActivity.kt")
main = main_file.read_text(encoding="utf-8")
old_result = "UNLOCK_SUCCESS_LOCK_TASK_EXITED_AND_POLICIES_CLEARED"
new_result = "UNLOCK_SUCCESS_LOCK_TASK_EXITED_FACTORY_RESET_STILL_BLOCKED"
if old_result in main:
    main = main.replace(old_result, new_result, 1)
elif new_result not in main:
    raise SystemExit("No se encontró el resultado de UNLOCK para actualizar su descripción.")
main_file.write_text(main, encoding="utf-8")

device_file.write_text(source, encoding="utf-8")
print("PASS: Android DISALLOW_FACTORY_RESET stays active after normal unlock.")
print("PASS: unlock result explicitly reports that factory reset remains blocked.")
print("PASS: Android Settings factory reset remains blocked for the enrolled customer.")
print("PASS: uninstall and safe-boot policies keep their existing authenticated-unlock behavior.")
