#!/usr/bin/env python3
"""Inject the isolated EFRP helper into the Android source extracted by android.yml.

No account identifiers are stored here. The helper accepts a server-supplied list
at runtime; wiring that authenticated provisioning response is a separate step.
"""
from pathlib import Path

candidates = [
    Path("buildsrc/CREDIXCEL-Control/android/app/src/main/java/com/credixcel/control/device/DeviceActions.kt"),
    Path("buildsrc/CREDIXCEL-Control/main/java/com/credixcel/control/device/DeviceActions.kt"),
]
target = next((p for p in candidates if p.is_file()), None)
if target is None:
    raise SystemExit("No se encontró DeviceActions.kt en las fuentes Android extraídas.")

text = target.read_text(encoding="utf-8")
marker = "    // CREDIXCEL_EFRP_ADMIN_POLICY_R1"
# The source archive may already contain the helper without our marker.
# Detect the Kotlin declaration itself to prevent duplicate overloads.
import re
if marker in text or re.search(
    r"\bfun\s+applyFrpPolicy\s*\(\s*context\s*:\s*Context",
    text,
):
    print("EFRP helper already present in DeviceActions.kt; no changes needed.")
    raise SystemExit(0)

import_line = "import android.app.admin.FactoryResetProtectionPolicy"
if import_line not in text:
    anchor = "import android.app.admin.DevicePolicyManager"
    if anchor not in text:
        raise SystemExit("DeviceActions.kt no contiene el import esperado de DevicePolicyManager.")
    text = text.replace(anchor, anchor + "\n" + import_line, 1)

method = r'''
    // CREDIXCEL_EFRP_ADMIN_POLICY_R1
    /**
     * Applies the Android Enterprise FRP allowlist.
     *
     * accountIds must be Google account user IDs supplied by the authenticated
     * CREDIXCEL provisioning service. Email addresses and device identifiers
     * are intentionally rejected. This method is not called automatically.
     *
     * On Device Owner devices Android documents this policy for untrusted
     * resets; a reset initiated from Settings may not trigger FRP.
     */
    fun applyFrpPolicy(context: Context, enabled: Boolean, accountIds: List<String>): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R || !isDeviceOwner(context)) return false

        val normalizedIds = accountIds.map { it.trim() }.distinct()
        if (enabled && normalizedIds.isEmpty()) return false
        if (normalizedIds.any { !it.matches(Regex("[0-9]{10,30}")) }) return false

        return try {
            val manager = dpm(context)
            val policy = if (enabled) {
                FactoryResetProtectionPolicy.Builder()
                    .setFactoryResetProtectionAccounts(normalizedIds)
                    .setFactoryResetProtectionEnabled(true)
                    .build()
            } else {
                null
            }

            manager.setFactoryResetProtectionPolicy(admin(context), policy)
            if (enabled) {
                val changed = Intent("com.google.android.gms.auth.FRP_CONFIG_CHANGED")
                    .setPackage("com.google.android.gms")
                context.sendBroadcast(changed)
            }
            val applied = manager.getFactoryResetProtectionPolicy(admin(context))
            if (!enabled) {
                applied == null
            } else {
                applied != null &&
                    applied.isFactoryResetProtectionEnabled &&
                    applied.factoryResetProtectionAccounts.toSet() == normalizedIds.toSet()
            }
        } catch (e: SecurityException) {
            android.util.Log.e("CREDIXCEL-EFRP", "EFRP rejected: Device Owner permission unavailable", e)
            false
        } catch (e: UnsupportedOperationException) {
            android.util.Log.e("CREDIXCEL-EFRP", "EFRP unsupported by this device/OEM", e)
            false
        } catch (e: RuntimeException) {
            android.util.Log.e("CREDIXCEL-EFRP", "EFRP application/readback failed", e)
            false
        }
    }
'''
# Insert immediately before the object's final closing brace.
pos = text.rfind("\n}")
if pos < 0:
    raise SystemExit("No se encontró el cierre final del objeto DeviceActions.")
text = text[:pos] + "\n" + method + text[pos:]
target.write_text(text, encoding="utf-8")
print(f"EFRP helper injected into {target}")
