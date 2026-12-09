#!/usr/bin/env python3
"""Apply CREDIXCEL 1.4.10 enrollment-aware configuration guard."""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    raise SystemExit("Uso: fixed28-enrollment-visibility-guard.py PROJECT_DIR")

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"

def replace_once(path, old, new, label):
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"{label}: se esperaba una coincidencia y se encontraron {count}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")

# The server's authenticated sync response is the source of truth for completion.
api = base / "network/Api.kt"
replace_once(
    api,
    "    val contractStatus: String? = null,\n",
    "    val contractStatus: String? = null,\n    val enrollmentComplete: Boolean = false,\n",
    "DeviceState.enrollmentComplete"
)

prefs = base / "data/Prefs.kt"
replace_once(
    prefs,
    "    var protectionActive: Boolean\n",
    """    /** True only after the server has confirmed 100% enrollment. */
    var enrollmentComplete: Boolean
        get() = p.getBoolean("enrollment_complete", false)
        set(value) { p.edit().putBoolean("enrollment_complete", value).commit() }

    var protectionActive: Boolean
""",
    "Prefs.enrollmentComplete"
)

main = base / "MainActivity.kt"
text = main.read_text(encoding="utf-8")
if "import androidx.compose.runtime.LaunchedEffect" not in text:
    text = text.replace(
        "import androidx.compose.runtime.Composable\n",
        "import androidx.compose.runtime.Composable\nimport androidx.compose.runtime.LaunchedEffect\n",
        1
    )
if "import kotlinx.coroutines.delay" not in text:
    text = text.replace(
        "import androidx.compose.runtime.LaunchedEffect\n",
        "import androidx.compose.runtime.LaunchedEffect\nimport kotlinx.coroutines.delay\n",
        1
    )
anchor = """        var hasCredentials by remember {
            mutableStateOf(!prefs.deviceId.isNullOrBlank() && !prefs.token.isNullOrBlank())
        }
"""
if text.count(anchor) != 1:
    raise SystemExit("No se encontró el estado hasCredentials esperado")
text = text.replace(anchor, anchor + """        var enrollmentComplete by remember { mutableStateOf(prefs.enrollmentComplete) }
""", 1)

# Existing installations without the local marker are checked against the authenticated server.
anchor = """        val isOwner = DeviceActions.isDeviceOwner(this@MainActivity)

        MaterialTheme {
"""
if text.count(anchor) != 1:
    raise SystemExit("No se encontró el punto de inicio de Compose")
text = text.replace(anchor, """        val isOwner = DeviceActions.isDeviceOwner(this@MainActivity)

        LaunchedEffect(hasCredentials, server) {
            if (hasCredentials) {
                // Debounce URL edits: a changed server value cancels this effect and restarts the delay.
                delay(1000)
                val storedId = prefs.deviceId
                val storedToken = prefs.token
                if (!storedId.isNullOrBlank() && !storedToken.isNullOrBlank()) {
                    try {
                        val remoteState = buildApi(server).sync(
                            mapOf("deviceId" to storedId, "deviceToken" to storedToken)
                        )
                        enrollmentComplete = remoteState.enrollmentComplete
                        prefs.enrollmentComplete = remoteState.enrollmentComplete
                    } catch (_: Exception) {
                        // Do not manufacture a completion state when the server cannot confirm it.
                        enrollmentComplete = prefs.enrollmentComplete
                    }
                }
            }
        }

        val configProtected = hasCredentials && enrollmentComplete

        MaterialTheme {
""", 1)

text = text.replace("enabled = !hasCredentials || configUnlocked", "enabled = !configProtected || configUnlocked")
text = text.replace("if (hasCredentials && !configUnlocked) {", "if (configProtected && !configUnlocked) {", 1)
text = text.replace("                    if (hasCredentials) {\n                        OutlinedButton(", "                    if (configProtected) {\n                        OutlinedButton(", 1)
text = text.replace(
    "enabled = !busy && code.isNotBlank() && (!hasCredentials || configUnlocked),",
    "enabled = !busy && code.isNotBlank() && (!configProtected || configUnlocked),",
    1
)
text = text.replace(
    "enabled = hasCredentials && !busy && configUnlocked,",
    "enabled = hasCredentials && !busy && (!configProtected || configUnlocked),",
    1
)

# A successful server-side completion is the only path that enables the guard.
text = text.replace(
    "                                    info = confirmServerEnrollment(prefs, server)\n",
    "                                    info = confirmServerEnrollment(prefs, server)\n                                    enrollmentComplete = prefs.enrollmentComplete\n",
    1
)
text = text.replace(
    "                                    confirmServerEnrollment(prefs, server)\n                                    val state = buildApi(server).sync(",
    "                                    confirmServerEnrollment(prefs, server)\n                                    enrollmentComplete = prefs.enrollmentComplete\n                                    val state = buildApi(server).sync(",
    1
)
text = text.replace(
    "                                    val device = state.status.trim().uppercase()\n",
    "                                    enrollmentComplete = state.enrollmentComplete\n                                    prefs.enrollmentComplete = state.enrollmentComplete\n                                    val device = state.status.trim().uppercase()\n",
    1
)
main.write_text(text, encoding="utf-8")

# Persist only after the server returns an explicit completion confirmation.
main_text = main.read_text(encoding="utf-8")
anchor = """        if (!completed.completed || !completed.enrollmentComplete) {
            throw IllegalStateException("El servidor no confirmó el enrolamiento.")
        }
        return "Enrolamiento confirmado por el servidor y Device Owner verificado."
"""
if main_text.count(anchor) != 1:
    raise SystemExit("No se encontró la confirmación de enrolamiento")
main_text = main_text.replace(anchor, """        if (!completed.completed || !completed.enrollmentComplete) {
            throw IllegalStateException("El servidor no confirmó el enrolamiento.")
        }
        prefs.enrollmentComplete = true
        return "Enrolamiento confirmado por el servidor y Device Owner verificado."
""", 1)
main.write_text(main_text, encoding="utf-8")

print("PASS: configuración protegida solo tras confirmación remota de enrolamiento completo.")
