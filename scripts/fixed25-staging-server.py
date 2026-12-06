from pathlib import Path
import sys

root = Path(sys.argv[1])
targets = [
    root / "android/app/src/main/java/com/credixcel/control/data/Prefs.kt",
    root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt",
]
production = "https://credixcel-control-server.onrender.com"
staging = "https://credixcel-adb-test-server-rohl.onrender.com"
for path in targets:
    text = path.read_text(encoding="utf-8")
    if production not in text:
        raise SystemExit(f"No se encontró la URL predeterminada esperada en {path}")
    text = text.replace(production, staging)
    path.write_text(text, encoding="utf-8")
    if path.name == "MainActivity.kt":
        launch_anchor = "        prefs = Prefs(this)\n"
        if launch_anchor not in text:
            raise SystemExit("No se encontró la inicialización de Prefs para fijar el servidor de pruebas")
        text = text.replace(launch_anchor, launch_anchor + "        prefs.serverUrl = DEFAULT_SERVER\n", 1)
        path.write_text(text, encoding="utf-8")
print("PASS: CREDIXCEL 1.4.5 fija siempre el servidor ADB de pruebas incluso al actualizar una instalación existente; producción no se modifica.")
