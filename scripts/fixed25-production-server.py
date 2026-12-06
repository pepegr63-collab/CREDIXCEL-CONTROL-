from pathlib import Path
import sys

root = Path(sys.argv[1])
production = "https://credixcel-control-server.onrender.com"
targets = [
    root / "android/app/src/main/java/com/credixcel/control/data/Prefs.kt",
    root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt",
]
for path in targets:
    text = path.read_text(encoding="utf-8")
    if production not in text:
        raise SystemExit(f"No se encontró la URL de producción esperada en {path}")
    if path.name == "MainActivity.kt":
        anchor = "        prefs = Prefs(this)\n"
        if anchor not in text:
            raise SystemExit("No se encontró la inicialización de Prefs en MainActivity")
        if "prefs.serverUrl = DEFAULT_SERVER" not in text:
            text = text.replace(anchor, anchor + "        prefs.serverUrl = DEFAULT_SERVER\n", 1)
        if f'private const val DEFAULT_SERVER = "{production}"' not in text:
            raise SystemExit("DEFAULT_SERVER no apunta al servidor principal de CREDIXCEL")
    path.write_text(text, encoding="utf-8")
print("PASS: CREDIXCEL 1.4.5 fija el servidor principal incluso al actualizar instalaciones con una URL de pruebas guardada.")
