#!/usr/bin/env python3
"""Read-only audit of Android sources embedded in the release ZIP."""
from pathlib import Path
from zipfile import ZipFile

archive = Path("CREDIXCEL-Control-fixed7-sin-bloqueos.zip")
if not archive.is_file():
    raise SystemExit("No se encontró el ZIP Android de producción.")
with ZipFile(archive) as z:
    names = [n for n in z.namelist() if n.startswith("CREDIXCEL-Control/android/")]
    print("=== ARCHIVOS ANDROID EN EL ZIP ===")
    for name in names:
        if not name.endswith("/"):
            print(name)
    targets = (
        "AndroidManifest.xml", "MainActivity.kt", "Prefs.kt",
        "CredixcelDeviceAdminReceiver.kt", "DeviceActions.kt",
        "CredixcelBootReceiver.kt"
    )
    print("=== CONTENIDO DE ARCHIVOS CLAVE ===")
    for name in names:
        if not name.endswith(targets):
            continue
        raw = z.read(name)
        try:
            source = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        print(f"\\n--- {name} ({len(source.splitlines())} líneas) ---")
        lines = source.splitlines()
        if name.endswith(("AndroidManifest.xml", "Prefs.kt", "CredixcelDeviceAdminReceiver.kt", "DeviceActions.kt", "CredixcelBootReceiver.kt")):
            print(source[:24000])
            continue
        # MainActivity: show all settings/sync/admin-related code with line numbers.
        needles = ("serverUrl", "enrollmentCode", "sync", "Sync", "OutlinedTextField",
                   "Button(", "DevicePolicy", "setApplicationHidden", "DISALLOW")
        selected = set()
        for i, line in enumerate(lines):
            if any(term.lower() in line.lower() for term in needles):
                selected.update(range(max(0, i - 5), min(len(lines), i + 8)))
        last = -2
        for i in sorted(selected):
            if i > last + 1:
                print("...")
            print(f"{i+1:04d}: {lines[i]}")
            last = i
