#!/usr/bin/env python3
"""Replace and audit the EFRP helper in the extracted Android sources."""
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
pattern = re.compile(
    r"(?m)^([ \t]*)fun\s+applyFrpPolicy\s*\(\s*context\s*:\s*Context"
)
match = pattern.search(source)
if not match:
    raise SystemExit("EFRP: no se encontró applyFrpPolicy en el código fuente extraído.")

start = match.start()
brace_start = source.find("{", match.end())
if brace_start < 0:
    raise SystemExit("EFRP: la función no tiene cuerpo.")

depth = 0
in_string = False
escaped = False
end = None
for i in range(brace_start, len(source)):
    ch = source[i]
    if in_string:
        if escaped:
            escaped = False
        elif ch == "\\":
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
    raise SystemExit("EFRP: llaves desbalanceadas en applyFrpPolicy.")

indent = match.group(1)
replacement = '''{indent}fun applyFrpPolicy(context: Context, enabled: Boolean, accountIds: List<String>): Boolean {{
{indent}    if (!isDeviceOwner(context) || Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return false
{indent}    val normalizedAccounts = accountIds.map {{ it.trim() }}.filter {{ it.isNotEmpty() }}.distinct()
{indent}    if (enabled && (normalizedAccounts.isEmpty() || normalizedAccounts.any {{ !it.matches(Regex("[0-9]{{10,30}}")) }})) return false
{indent}    val expectedAccounts = if (enabled) normalizedAccounts.toSet() else emptySet()
{indent}    return try {{
{indent}        val policy = FactoryResetProtectionPolicy.Builder()
{indent}            .setFactoryResetProtectionEnabled(enabled)
{indent}            .setFactoryResetProtectionAccounts(expectedAccounts.toList())
{indent}            .build()
{indent}        val manager = dpm(context)
{indent}        manager.setFactoryResetProtectionPolicy(admin(context), policy)
{indent}        context.sendBroadcast(Intent("com.google.android.gms.auth.FRP_CONFIG_CHANGED").apply {{
{indent}            setPackage("com.google.android.gms")
{indent}        }})
{indent}        val applied = manager.getFactoryResetProtectionPolicy(admin(context)) ?: return false
{indent}        applied.isFactoryResetProtectionEnabled() == enabled &&
{indent}            applied.getFactoryResetProtectionAccounts().toSet() == expectedAccounts
{indent}    }} catch (_: UnsupportedOperationException) {{
{indent}        false
{indent}    }} catch (_: SecurityException) {{
{indent}        false
{indent}    }} catch (_: RuntimeException) {{
{indent}        false
{indent}    }}
{indent}}}'''.format(indent=indent)

updated = source[:start] + replacement + source[end:]
target.write_text(updated, encoding="utf-8")

# Re-read the written source and verify the actual replacement.
verified = target.read_text(encoding="utf-8")
check = pattern.search(verified)
if not check:
    raise SystemExit("EFRP: no se pudo verificar la función reemplazada.")

# Locate the Kotlin body while ignoring braces inside strings and comments.
signature_end = verified.find(")", check.end())
if signature_end < 0:
    raise SystemExit("EFRP: firma incompleta en applyFrpPolicy.")
body_start = verified.find("{", signature_end)
if body_start < 0:
    raise SystemExit("EFRP: no se encontró el inicio del cuerpo.")

depth = 0
state = "code"
escaped = False
body_end = None
i = body_start
while i < len(verified):
    ch = verified[i]
    nxt = verified[i + 1] if i + 1 < len(verified) else ""
    if state == "line_comment":
        if ch == "\\n":
            state = "code"
    elif state == "block_comment":
        if ch == "*" and nxt == "/":
            state = "code"
            i += 1
    elif state == "string":
        if escaped:
            escaped = False
        elif ch == "\\\\":
            escaped = True
        elif ch == '"':
            state = "code"
    elif state == "char":
        if escaped:
            escaped = False
        elif ch == "\\\\":
            escaped = True
        elif ch == "'":
            state = "code"
    else:
        if ch == "/" and nxt == "/":
            state = "line_comment"
            i += 1
        elif ch == "/" and nxt == "*":
            state = "block_comment"
            i += 1
        elif ch == '"':
            state = "string"
        elif ch == "'":
            state = "char"
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                body_end = i + 1
                break
    i += 1

if body_end is None:
    raise SystemExit("EFRP: cuerpo reemplazado con llaves desbalanceadas.")
function = verified[check.start():body_end]
required = [
    "isDeviceOwner(context)",
    "Build.VERSION_CODES.R",
    "normalizedAccounts.isEmpty()",
    'Regex("[0-9]{10,30}")',
    "setFactoryResetProtectionEnabled(enabled)",
    "setFactoryResetProtectionAccounts",
    "setFactoryResetProtectionPolicy",
    "getFactoryResetProtectionPolicy",
    "isFactoryResetProtectionEnabled() == enabled",
    "getFactoryResetProtectionAccounts().toSet() == expectedAccounts",
    "FRP_CONFIG_CHANGED",
]
missing = [token for token in required if token not in function]
print("EFRP_SOURCE=" + str(target))
print("EFRP_AUDIT_FUNCTION_CHARS=" + str(len(function)))
print("EFRP_AUDIT_BEGIN")
print(function)
print("EFRP_AUDIT_END")
if missing:
    print("EFRP_AUDIT_MISSING=" + ",".join(missing))
    raise SystemExit("EFRP: la función reemplazada no superó la verificación.")
print("EFRP_AUDIT_CHECKS=PASS")
