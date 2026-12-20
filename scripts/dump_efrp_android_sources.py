#!/usr/bin/env python3
"""Emit complete, bounded Android integration source files for the EFRP wiring review."""
from pathlib import Path
import base64
import zipfile

root = Path("buildsrc/CREDIXCEL-Control/android/app/src/main")
if not root.exists():
    root = Path("buildsrc/CREDIXCEL-Control")

wanted = {"MainActivity.kt", "Prefs.kt", "Api.kt", "DeviceActions.kt"}
found = []
for path in sorted(root.rglob("*.kt")):
    if path.name in wanted:
        found.append(path)

if not found:
    raise SystemExit("EFRP_SOURCE_DUMP=FAIL: no se localizaron fuentes Kotlin objetivo")

bundle = Path("efrp-android-source-snapshot.zip")
with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
    for path in found:
        archive.write(path, path.relative_to(root))

for path in found:
    print("\\n=== EFRP_SOURCE_BEGIN:" + path.as_posix() + " ===")
    content = path.read_text(encoding="utf-8")
    # Keep logs bounded; fail rather than silently truncate a file needed for integration.
    if len(content) > 24000:
        raise SystemExit("EFRP_SOURCE_DUMP=FAIL: archivo demasiado grande: " + path.name)
    print(content)
    print("=== EFRP_SOURCE_END:" + path.name + " ===")
    encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
    print("=== EFRP_SOURCE_BASE64_BEGIN:" + path.name + " ===")
    for offset in range(0, len(encoded), 76):
        print(encoded[offset:offset + 76])
    print("=== EFRP_SOURCE_BASE64_END:" + path.name + " ===")

missing = wanted - {p.name for p in found}
if missing:
    raise SystemExit("EFRP_SOURCE_DUMP=FAIL: faltan " + ",".join(sorted(missing)))
print("EFRP_SOURCE_DUMP=PASS")
