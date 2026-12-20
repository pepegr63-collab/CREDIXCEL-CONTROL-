#!/usr/bin/env python3
"""Inject or audit the isolated EFRP helper in extracted Android sources."""
from pathlib import Path
import re

candidates = [
    Path("buildsrc/CREDIXCEL-Control/android/app/src/main/java/com/credixcel/control/device/DeviceActions.kt"),
    Path("buildsrc/CREDIXCEL-Control/main/java/com/credixcel/control/device/DeviceActions.kt"),
]
target = next((p for p in candidates if p.is_file()), None)
if target is None:
    raise SystemExit("No se encontró DeviceActions.kt en las fuentes Android extraídas.")

source = target.read_text(encoding="utf-8")
pattern = re.compile(r"\\bfun\\s+applyFrpPolicy\\s*\\(\\s*context\\s*:\\s*Context")
match = pattern.search(source)

if match:
    # Extract the complete Kotlin function using balanced braces, ignoring braces in strings/comments.
    start = source.rfind("\n", 0, match.start()) + 1
    brace_start = source.find("{", match.end())
    if brace_start < 0:
        raise SystemExit("EFRP audit: declaration found but function body is missing.")
    depth = 0
    in_string = False
    escaped = False
    end = None
    for i in range(brace_start, len(source)):
        ch = source[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end is None:
        raise SystemExit("EFRP audit: function braces are unbalanced.")
    function = source[start:end]
    print("EFRP_AUDIT_BEGIN")
    print(function)
    print("EFRP_AUDIT_END")
    required = [
        "Build.VERSION_CODES.R",
        "isDeviceOwner(context)",
        "FactoryResetProtectionPolicy.Builder()",
        "setFactoryResetProtectionAccounts",
        "setFactoryResetProtectionEnabled(true)",
        "setFactoryResetProtectionPolicy",
        "getFactoryResetProtectionPolicy",
        "FRP_CONFIG_CHANGED",
    ]
    missing = [token for token in required if token not in function]
    if missing:
        print("EFRP_AUDIT_MISSING=" + ",".join(missing))
        raise SystemExit("EFRP helper exists but does not meet the expected implementation checks.")
    print("EFRP_AUDIT_CHECKS=PASS")
    raise SystemExit(0)

print("EFRP helper not found; injecting the reviewed implementation.")
marker = "import android.app.admin.FactoryResetProtectionPolicy"
if marker not in source:
    anchor = "import android.app.admin.DevicePolicyManager"
    if anchor not in source:
        raise SystemExit("DeviceActions.kt no contiene el import esperado de DevicePolicyManager.")
    source = source.replace(anchor, anchor + "\\n" + marker, 1)

method = r'''
    // CREDIXCEL_EFRP_ADMIN_POLICY_R1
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
            } else null
            manager.setFactoryResetProtectionPolicy(admin(context), policy)
            if (enabled) {
                context.sendBroadcast(
                    Intent("com.google.android.gms.auth.FRP_CONFIG_CHANGED")
                        .setPackage("com.google.android.gms")
                )
            }
            val applied = manager.getFactoryResetProtectionPolicy(admin(context))
            if (!enabled) applied == null else
                applied != null && applied.isFactoryResetProtectionEnabled &&
                applied.factoryResetProtectionAccounts.toSet() == normalizedIds.toSet()
        } catch (e: SecurityException) {
            android.util.Log.e("CREDIXCEL-EFRP", "EFRP permission unavailable", e)
            false
        } catch (e: UnsupportedOperationException) {
            android.util.Log.e("CREDIXCEL-EFRP", "EFRP unsupported", e)
            false
        } catch (e: RuntimeException) {
            android.util.Log.e("CREDIXCEL-EFRP", "EFRP application/readback failed", e)
            false
        }
    }
'''
pos = source.rfind("\\n}")
if pos < 0:
    raise SystemExit("No se encontró el cierre final del objeto DeviceActions.")
source = source[:pos] + "\\n" + method + source[pos:]
target.write_text(source, encoding="utf-8")
print(f"EFRP helper injected into {target}")
