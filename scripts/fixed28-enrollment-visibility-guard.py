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


# Persist command execution results so an ACK retry never repeats an UNLOCK operation.
replace_once(
    prefs,
    """    fun clearPendingCommand() {
        p.edit().remove("pending_command_id").remove("pending_command_action").commit()
    }
""",
    """    var pendingCommandResult: String?
        get() = p.getString("pending_command_result", null)
        set(value) { p.edit().putString("pending_command_result", value).commit() }

    var pendingCommandSuccess: Boolean?
        get() = if (p.contains("pending_command_success")) p.getBoolean("pending_command_success", false) else null
        set(value) {
            if (value == null) p.edit().remove("pending_command_success").commit()
            else p.edit().putBoolean("pending_command_success", value).commit()
        }

    fun savePendingCommandResult(success: Boolean, result: String): Boolean =
        p.edit().putBoolean("pending_command_success", success)
            .putString("pending_command_result", result).commit()

    fun clearPendingCommand() {
        p.edit().remove("pending_command_id")
            .remove("pending_command_action")
            .remove("pending_command_result")
            .remove("pending_command_success")
            .commit()
    }
""",
    "Prefs durable command result"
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

replace_once(
    main,
    """    private fun processPendingCommand() {
        if (commandProcessing || !::prefs.isInitialized) return
        val commandId = prefs.pendingCommandId ?: return
        val action = prefs.pendingCommandAction ?: return
        commandProcessing = true
        lifecycleScope.launch {
            try {
                val (success, result) = when (action) {
                    "LOCK_DEVICE" -> {
                        val message = activateKiosk()
                        (prefs.protectionActive && getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_LOCKED) to message
                    }
                    "UNLOCK_DEVICE" -> {
                        val message = releaseKiosk()
                        (!prefs.protectionActive && getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_NONE) to message
                    }
                    else -> false to "UNSUPPORTED_COMMAND:$action"
                }
                val acknowledged = withContext(Dispatchers.IO) {
                    runCatching {
                        val id = prefs.deviceId ?: error("MISSING_DEVICE_ID")
                        val deviceToken = prefs.token ?: error("MISSING_DEVICE_TOKEN")
                        buildApi(prefs.serverUrl).acknowledgeCommand(CommandAckRequest(id, deviceToken, commandId, success, result)).acknowledged
                    }.getOrDefault(false)
                }
                if (acknowledged) {
                    prefs.clearPendingCommand()
                    if (action == "UNLOCK_DEVICE" && success) {
                        returnToSystemHome()
                    }
                }
            } finally {
                commandProcessing = false
            }
        }
    }
""",
    """    private fun processPendingCommand() {
        if (commandProcessing || !::prefs.isInitialized) return
        val commandId = prefs.pendingCommandId ?: return
        val action = prefs.pendingCommandAction ?: return
        commandProcessing = true
        lifecycleScope.launch {
            try {
                // Reuse a saved result after process/network failure; never repeat a completed UNLOCK.
                val cachedResult = prefs.pendingCommandResult
                val outcome = if (cachedResult != null && prefs.pendingCommandSuccess != null) {
                    (prefs.pendingCommandSuccess == true) to cachedResult
                } else {
                    val executed = when (action) {
                        "LOCK_DEVICE" -> {
                            val message = activateKiosk()
                            (prefs.protectionActive && getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_LOCKED) to message
                        }
                        "UNLOCK_DEVICE" -> {
                            val message = releaseKiosk()
                            (!prefs.protectionActive && getSystemService(ActivityManager::class.java).lockTaskModeState == ActivityManager.LOCK_TASK_MODE_NONE) to message
                        }
                        else -> false to "UNSUPPORTED_COMMAND:$action"
                    }
                    check(prefs.savePendingCommandResult(executed.first, executed.second)) {
                        "PENDING_COMMAND_RESULT_NOT_PERSISTED"
                    }
                    executed
                }
                val (success, result) = outcome
                val acknowledged = withContext(Dispatchers.IO) {
                    var accepted = false
                    for (attempt in 0 until 5) {
                        try {
                            val id = prefs.deviceId ?: error("MISSING_DEVICE_ID")
                            val deviceToken = prefs.token ?: error("MISSING_DEVICE_TOKEN")
                            accepted = buildApi(prefs.serverUrl).acknowledgeCommand(
                                CommandAckRequest(id, deviceToken, commandId, success, result)
                            ).acknowledged
                            if (accepted) break
                        } catch (error: Exception) {
                            android.util.Log.w("CredixcelCommand", "ACK attempt ${attempt + 1} failed", error)
                        }
                        if (attempt < 4) delay(1_000L shl attempt)
                    }
                    accepted
                }
                if (acknowledged) {
                    prefs.clearPendingCommand()
                    if (action == "UNLOCK_DEVICE" && success) returnToSystemHome()
                } else {
                    android.util.Log.e("CredixcelCommand", "ACK remains pending; saved result retained for retry on next resume")
                }
            } finally {
                commandProcessing = false
            }
        }
    }
""",
    "MainActivity durable UNLOCK ACK retry"
)

service = base / "messaging/CredixcelMessagingService.kt"
replace_once(
    service,
    """        val intent = Intent(this, MainActivity::class.java).addFlags(
            Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
        )
        return try {
            val options = ActivityOptions.makeBasic()
            if (action == "LOCK_DEVICE" && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                options.setLockTaskEnabled(true)
            }
            startActivity(intent, options.toBundle())
            true
        } catch (e: Exception) {
            Log.w("CredixcelFCM", "Android did not allow automatic command activity launch", e)
            false
        }
""",
    """        val intent = Intent(this, MainActivity::class.java).addFlags(
            Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
        )
        return try {
            val creatorOptions = ActivityOptions.makeBasic()
            if (Build.VERSION.SDK_INT >= 34) {
                creatorOptions.pendingIntentCreatorBackgroundActivityStartMode =
                    ActivityOptions.MODE_BACKGROUND_ACTIVITY_START_ALLOWED
            }
            val requestCode = if (action == "UNLOCK_DEVICE") 1208 else 1209
            val pending = PendingIntent.getActivity(
                this, requestCode, intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
                creatorOptions.toBundle()
            )
            val sendOptions = ActivityOptions.makeBasic()
            if (Build.VERSION.SDK_INT >= 34) {
                sendOptions.pendingIntentBackgroundActivityStartMode =
                    ActivityOptions.MODE_BACKGROUND_ACTIVITY_START_ALLOWED
            }
            if (action == "LOCK_DEVICE" && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                sendOptions.setLockTaskEnabled(true)
            }
            pending.send(this, 0, null, null, null, null, sendOptions.toBundle())
            true
        } catch (e: Exception) {
            Log.w("CredixcelFCM", "Android did not allow automatic command activity launch", e)
            false
        }
""",
    "FCM PendingIntent BAL opt-in for authenticated commands"
)
replace_once(
    service,
    """        val intent = Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val pending = PendingIntent.getActivity(this, 1207, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
""",
    """        val intent = Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val creatorOptions = ActivityOptions.makeBasic()
        if (Build.VERSION.SDK_INT >= 34) {
            creatorOptions.pendingIntentCreatorBackgroundActivityStartMode =
                ActivityOptions.MODE_BACKGROUND_ACTIVITY_START_ALLOWED
        }
        val pending = PendingIntent.getActivity(
            this, 1207, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            creatorOptions.toBundle()
        )
""",
    "Notification PendingIntent BAL opt-in"
)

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



# Keep the Android notification shade available in Lock Task so the authenticated
# UNLOCK notification remains reachable when BAL blocks an automatic Activity launch.
device = base / "device/DeviceActions.kt"
replace_once(
    device,
    """            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                manager.setLockTaskFeatures(admin(context), 0)
            }
""",
    """            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                // Expose notifications only; do not enable HOME, OVERVIEW, or QUICK_SETTINGS.
                manager.setLockTaskFeatures(
                    admin(context),
                    DevicePolicyManager.LOCK_TASK_FEATURE_NOTIFICATIONS
                )
                android.util.Log.i(
                    "CredixcelKiosk",
                    "Lock Task notification shade enabled; HOME/OVERVIEW/QUICK_SETTINGS remain disabled"
                )
            }
""",
    "Lock Task notification fallback for authenticated UNLOCK"
)

# Clear any previous command outcome atomically when a new command is persisted.
replace_once(
    prefs,
    """    fun savePendingCommand(id: String, action: String): Boolean =
        p.edit().putString("pending_command_id", id).putString("pending_command_action", action).commit()
""",
    """    fun savePendingCommand(id: String, action: String): Boolean =
        p.edit()
            .putString("pending_command_id", id)
            .putString("pending_command_action", action)
            .remove("pending_command_result")
            .remove("pending_command_success")
            .commit()
""",
    "Prefs clear stale command result"
)

print("PASS: enrolment guard, durable UNLOCK ACK, and Lock Task notification fallback.")
