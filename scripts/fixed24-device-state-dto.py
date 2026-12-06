#!/usr/bin/env python3
"""Move enrollmentComplete to DeviceState, where the sync response actually exposes it."""
from pathlib import Path
import sys
root = Path(sys.argv[1]).resolve()
api = root / "android/app/src/main/java/com/credixcel/control/network/Api.kt"
if not api.exists():
    raise SystemExit("No se encontró Api.kt")
s = api.read_text(encoding="utf-8")
start = s.index("data class EnrollResponse(")
end = s.index("\n)", start)
block = s[start:end].replace(",\n    val enrollmentComplete: Boolean = false", "")
s = s[:start] + block + s[end:]
start = s.index("data class DeviceState(")
end = s.index("\n)", start)
block = s[start:end]
if "val enrollmentComplete: Boolean" not in block:
    marker = "    val lockMessage: LockMessage? = null"
    if marker not in block:
        raise SystemExit("No se encontró lockMessage dentro de DeviceState")
    block = block.replace(marker, marker + ",\n    val enrollmentComplete: Boolean = false", 1)
s = s[:start] + block + s[end:]
api.write_text(s, encoding="utf-8")
print("PASS: enrollmentComplete está declarado en DeviceState, no en EnrollResponse")
