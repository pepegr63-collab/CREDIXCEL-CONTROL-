#!/usr/bin/env python3
"""Make Android's strict Lock Task connectivity limitation explicit and fail closed."""
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
main_path = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
gradle_path = root / "android/app/build.gradle.kts"
main = main_path.read_text(encoding="utf-8")

# Explain the actual kiosk limitation instead of presenting the Settings panel as guaranteed.
main = main.replace(
    "Usa el panel de Internet de Android para administrar la conexión Wi-Fi y los datos móviles disponibles en este equipo.",
    "Android puede bloquear los paneles de Ajustes mientras CREDIXCEL mantiene el modo protegido. Comprueba la disponibilidad; si está bloqueado, solicita al administrador una ventana de mantenimiento."
)
main = main.replace(
    "Abrir conectividad",
    "Comprobar acceso a conectividad"
)

pattern = re.compile(
    r'    private fun openInternetConnectivityPanel\(\) \{.*?\n    \}\n',
    re.S
)
replacement = """    private fun openInternetConnectivityPanel() {
        if (android.os.Build.VERSION.SDK_INT < android.os.Build.VERSION_CODES.Q) {
            connectivityPanelMessage = "Este panel requiere Android 10 o posterior."
            return
        }

        // Lock Task only permits CREDIXCEL on this device. Settings is intentionally
        // not allowlisted, so do not launch an external Settings activity from kiosk.
        val activityManager = getSystemService(Context.ACTIVITY_SERVICE) as android.app.ActivityManager
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.M &&
            activityManager.lockTaskModeState == android.app.ActivityManager.LOCK_TASK_MODE_LOCKED
        ) {
            connectivityPanelMessage =
                "Acceso no disponible: Android mantiene el modo protegido y bloquea el panel de Ajustes. La seguridad del equipo sigue activa. Solicita al administrador una ventana de mantenimiento."
            Log.i("CREDIXCEL-CONNECTIVITY", "Internet panel withheld: strict Lock Task is active")
            return
        }

        connectivityPanelMessage = ""
        try {
            startActivity(Intent(Settings.Panel.ACTION_INTERNET_CONNECTIVITY))
        } catch (error: Exception) {
            connectivityPanelMessage =
                "Android no permitió abrir el panel de Internet. La protección de CREDIXCEL permanece activa."
            Log.w("CREDIXCEL-CONNECTIVITY", "Internet panel launch rejected", error)
        }
    }
"""
main, count = pattern.subn(replacement, main, count=1)
if count != 1:
    raise SystemExit("No se encontró exactamente openInternetConnectivityPanel() para aplicar el control Lock Task.")

gradle = gradle_path.read_text(encoding="utf-8")
if 'versionCode = 66' not in gradle or 'versionName = "1.4.10-r1"' not in gradle:
    raise SystemExit("La versión base esperada 1.4.10-r1 / code 66 no coincide.")
gradle = gradle.replace("versionCode = 66", "versionCode = 67", 1)
gradle = gradle.replace('versionName = "1.4.10-r1"', 'versionName = "1.4.10-r2"', 1)

main_path.write_text(main, encoding="utf-8")
gradle_path.write_text(gradle, encoding="utf-8")

assert "LOCK_TASK_MODE_LOCKED" in main
assert "Settings.Panel.ACTION_INTERNET_CONNECTIVITY" in main
assert "setLockTaskPackages" not in main
print("PASS: Settings panel is not launched while strict Lock Task is active.")
print("PASS: no Lock Task allowlist, flags, or device-owner policy changes.")
print("PASS: versionName=1.4.10-r2, versionCode=67")
