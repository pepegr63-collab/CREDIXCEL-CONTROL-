#!/usr/bin/env python3
"""Audit the EFRP helper in the Android sources extracted by android.yml."""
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
match = re.search(r"\bfun\s+applyFrpPolicy\s*\(\s*context\s*:\s*Context", source)
if not match:
    raise SystemExit("EFRP audit: no se encontró applyFrpPolicy en el código fuente extraído.")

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
