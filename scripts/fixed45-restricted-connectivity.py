#!/usr/bin/env python3
"""Add a dedicated, restricted Internet-connectivity entry screen to CREDIXCEL."""
from pathlib import Path
import sys

root = Path(sys.argv[1])
main_path = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
gradle_path = root / "android/app/build.gradle.kts"
main = main_path.read_text(encoding="utf-8")

state_anchor = "    private var lockPendingVisible by mutableStateOf(false)\n"
if state_anchor not in main:
    raise SystemExit("No se encontró el estado de pantalla de bloqueo.")
if "connectivityScreenVisible" not in main:
    main = main.replace(
        state_anchor,
        state_anchor +
        "    private var connectivityScreenVisible by mutableStateOf(false)\n"
        "    private var connectivityPanelMessage by mutableStateOf(\"\")\n",
        1
    )

content_anchor = """        setContent {
            when {
                lockScreenVisible -> AdminLockScreen()
                lockPendingVisible -> AdminLockPendingScreen()
                else -> App(prefs)
            }
        }"""
content_replacement = """        setContent {
            when {
                lockScreenVisible && connectivityScreenVisible -> ConnectivityAccessScreen()
                lockScreenVisible -> AdminLockScreen()
                lockPendingVisible -> AdminLockPendingScreen()
                else -> App(prefs)
            }
        }"""
if content_anchor in main:
    main = main.replace(content_anchor, content_replacement, 1)
elif "lockScreenVisible && connectivityScreenVisible -> ConnectivityAccessScreen()" not in main:
    raise SystemExit("No se encontró el bloque setContent esperado.")

old_screen = """                    Text("Se conservan disponibles los controles de energía, la pantalla de seguridad y las notificaciones del sistema.", modifier = Modifier.padding(top = 12.dp), style = MaterialTheme.typography.bodySmall)
"""
new_screen = """                    Text("La conectividad se administra desde una pantalla limitada. Los demás controles del sistema permanecen restringidos.", modifier = Modifier.padding(top = 12.dp), style = MaterialTheme.typography.bodySmall)
                    Button(
                        onClick = {
                            connectivityPanelMessage = ""
                            connectivityScreenVisible = true
                        },
                        modifier = Modifier.fillMaxWidth().padding(top = 20.dp)
                    ) { Text("Wi-Fi y datos móviles") }
"""
if old_screen in main:
    main = main.replace(old_screen, new_screen, 1)
elif 'Text("Wi-Fi y datos móviles")' not in main:
    raise SystemExit("No se encontró el texto de estado de la pantalla bloqueada.")

if "private fun openInternetConnectivityPanel()" not in main:
    screen_anchor = "    @Composable\n    private fun AdminLockScreen() {"
    connectivity_code = """    @Composable
    private fun ConnectivityAccessScreen() {
        MaterialTheme {
            Surface(Modifier.fillMaxSize()) {
                Column(Modifier.fillMaxSize().padding(28.dp), verticalArrangement = Arrangement.Center) {
                    Text("CONECTIVIDAD", style = MaterialTheme.typography.headlineMedium)
                    Text(
                        "Usa el panel de Internet de Android para administrar la conexión Wi-Fi y los datos móviles disponibles en este equipo.",
                        modifier = Modifier.padding(top = 16.dp)
                    )
                    Text(
                        "CREDIXCEL no habilita el panel rápido completo ni agrega Ajustes a la lista permitida de Lock Task.",
                        modifier = Modifier.padding(top = 12.dp),
                        style = MaterialTheme.typography.bodySmall
                    )
                    Button(
                        onClick = { openInternetConnectivityPanel() },
                        modifier = Modifier.fillMaxWidth().padding(top = 22.dp)
                    ) { Text("Abrir conectividad") }
                    if (connectivityPanelMessage.isNotBlank()) {
                        Text(connectivityPanelMessage, modifier = Modifier.padding(top = 12.dp))
                    }
                    OutlinedButton(
                        onClick = { connectivityScreenVisible = false },
                        modifier = Modifier.fillMaxWidth().padding(top = 12.dp)
                    ) { Text("Volver al bloqueo") }
                }
            }
        }
    }

    private fun openInternetConnectivityPanel() {
        if (android.os.Build.VERSION.SDK_INT < android.os.Build.VERSION_CODES.Q) {
            connectivityPanelMessage = "Este panel de conectividad requiere Android 10 o posterior."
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
    if screen_anchor not in main:
        raise SystemExit("No se encontró el ancla de AdminLockScreen.")
    main = main.replace(screen_anchor, connectivity_code + screen_anchor, 1)

release_anchor = """            lockScreenVisible = false
            lockPendingVisible = false"""
if release_anchor in main:
    main = main.replace(
        release_anchor,
        """            lockScreenVisible = false
            connectivityScreenVisible = false
            lockPendingVisible = false""",
        1
    )

main_path.write_text(main, encoding="utf-8")

gradle = gradle_path.read_text(encoding="utf-8")
if 'versionCode = 65' not in gradle or 'versionName = "1.4.9-r17"' not in gradle:
    raise SystemExit("La versión base esperada 1.4.9-r17 / code 65 no coincide.")
gradle = gradle.replace("versionCode = 65", "versionCode = 66", 1)
gradle = gradle.replace('versionName = "1.4.9-r17"', 'versionName = "1.4.10-r1"', 1)
gradle_path.write_text(gradle, encoding="utf-8")

assert 'Settings.Panel.ACTION_INTERNET_CONNECTIVITY' in main
assert 'lockScreenVisible && connectivityScreenVisible' in main
assert 'setLockTaskPackages(admin(context), arrayOf(context.packageName))' not in main
print("PASS: dedicated connectivity entry screen added; Android Internet panel only; no Settings allowlist changes.")
print("PASS: versionName=1.4.10-r1, versionCode=66")
