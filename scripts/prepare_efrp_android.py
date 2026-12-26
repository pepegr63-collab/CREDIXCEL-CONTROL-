#!/usr/bin/env python3
"""Add the EFRP policy helper to the r11 DeviceActions without replacing Lock Task."""
from pathlib import Path
import re

candidates = [
    Path("buildsrc/CREDIXCEL-Control/android/app/src/main/java/com/credixcel/control/device/DeviceActions.kt"),
    Path("buildsrc/CREDIXCEL-Control/main/java/com/credixcel/control/device/DeviceActions.kt"),
]
target = next((p for p in candidates if p.is_file()), None)
if target is None:
    raise SystemExit("EFRP: no se encontró DeviceActions.kt en el árbol r11.")

source = target.read_text(encoding="utf-8")
if "fun applyFrpPolicy(" in source:
    raise SystemExit("EFRP: applyFrpPolicy ya existe; no se modifica para evitar duplicados.")
if "fun isDeviceOwner(context: Context)" not in source:
    raise SystemExit("EFRP: falta isDeviceOwner(context); no se puede verificar Device Owner.")
if "fun dpm(context: Context)" not in source or "fun admin(context: Context)" not in source:
    raise SystemExit("EFRP: faltan los helpers dpm/admin esperados en DeviceActions.")

function = """
    // EFRP helper added additively; existing kiosk/Lock Task methods remain untouched.
    fun applyFrpPolicy(context: Context, enabled: Boolean, accountIds: List<String>): Boolean {
        if (!isDeviceOwner(context) || android.os.Build.VERSION.SDK_INT < android.os.Build.VERSION_CODES.R) return false
        val normalizedAccounts = accountIds.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (enabled && (normalizedAccounts.isEmpty() || normalizedAccounts.any { !it.matches(Regex("[0-9]{10,30}")) })) return false
        val expectedAccounts = if (enabled) normalizedAccounts.toSet() else emptySet()
        return try {
            val policy = android.app.admin.FactoryResetProtectionPolicy.Builder()
                .setFactoryResetProtectionEnabled(enabled)
                .setFactoryResetProtectionAccounts(expectedAccounts.toList())
                .build()
            val manager = dpm(context)
            manager.setFactoryResetProtectionPolicy(admin(context), policy)
            context.sendBroadcast(android.content.Intent("com.google.android.gms.auth.FRP_CONFIG_CHANGED").apply {
                setPackage("com.google.android.gms")
            })
            val applied = manager.getFactoryResetProtectionPolicy(admin(context)) ?: return false
            applied.isFactoryResetProtectionEnabled() == enabled &&
                applied.getFactoryResetProtectionAccounts().toSet() == expectedAccounts
        } catch (_: UnsupportedOperationException) {
            false
        } catch (_: SecurityException) {
            false
        } catch (_: RuntimeException) {
            false
        }
    }
"""
# Insert immediately before the object's final brace; retain all existing methods byte-for-byte.
end = source.rfind("}")
if end < 0:
    raise SystemExit("EFRP: DeviceActions no tiene cierre de objeto.")
updated = source[:end] + function + source[end:]
target.write_text(updated, encoding="utf-8")
verified = target.read_text(encoding="utf-8")
for token in ("fun configureKiosk", "setLockTaskPackages", "fun isLockTaskPermitted", "fun applyFrpPolicy", "setFactoryResetProtectionPolicy", "getFactoryResetProtectionPolicy"):
    if token not in verified:
        raise SystemExit("EFRP: verificación fallida: falta " + token)
print("EFRP_ADDITIVE_HELPER=PASS")
print("LOCK_TASK_PRESERVED=PASS")
