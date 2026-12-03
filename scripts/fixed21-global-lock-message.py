#!/usr/bin/env python3
from pathlib import Path
import sys

if len(sys.argv) != 2:
    raise SystemExit("Uso: fixed21-global-lock-message.py PROJECT_DIR")
root = Path(sys.argv[1]) / "android/app/src/main/java/com/credixcel/control"

api = root / "network/Api.kt"
s = api.read_text()
if "data class LockMessage(" not in s:
    marker = "@Serializable\ndata class EnrollResponse("
    if marker not in s:
        raise SystemExit("No se encontró EnrollResponse en Api.kt")
    s = s.replace(marker, """@Serializable
data class LockMessage(
    val title: String,
    val body: String,
    val instructions: String
)

@Serializable
data class EnrollResponse(""", 1)
if "val lockMessage: LockMessage?" not in s:
    s = s.replace("""    val uninstallBlocked: Boolean = false
)

@Serializable
data class DeviceState(""", """    val uninstallBlocked: Boolean = false,
    val lockMessage: LockMessage? = null
)

@Serializable
data class DeviceState(""", 1)
    s = s.replace("""    val updatedAt: String? = null
)""", """    val updatedAt: String? = null,
    val lockMessage: LockMessage? = null
)""", 1)
api.write_text(s)

prefs_file = root / "data/Prefs.kt"
s = prefs_file.read_text()
if "var lockMessageTitle:" not in s:
    marker = "    var lastDeviceStatus: String?\n"
    if marker not in s:
        raise SystemExit("No se encontró lastDeviceStatus en Prefs.kt")
    s = s.replace(marker, """    var lockMessageTitle: String
        get() = p.getString("lock_message_title", "CREDIXCEL CONTROL DISPOSITIVO ADMINISTRADO")
            ?: "CREDIXCEL CONTROL DISPOSITIVO ADMINISTRADO"
        set(value) { p.edit().putString("lock_message_title", value).apply() }

    var lockMessageBody: String
        get() = p.getString("lock_message_body", "Este equipo tiene una restricción administrativa de CREDIXCEL.")
            ?: "Este equipo tiene una restricción administrativa de CREDIXCEL."
        set(value) { p.edit().putString("lock_message_body", value).apply() }

    var lockMessageInstructions: String
        get() = p.getString("lock_message_instructions", "La liberación requiere una orden UNLOCK_DEVICE autenticada desde el panel.")
            ?: "La liberación requiere una orden UNLOCK_DEVICE autenticada desde el panel."
        set(value) { p.edit().putString("lock_message_instructions", value).apply() }

    fun saveLockMessage(value: com.credixcel.control.network.LockMessage) {
        lockMessageTitle = value.title
        lockMessageBody = value.body
        lockMessageInstructions = value.instructions
    }

""" + marker, 1)
prefs_file.write_text(s)

main = root / "MainActivity.kt"
s = main.read_text()
s = s.replace("""                    Text("DISPOSITIVO ADMINISTRADO", style = MaterialTheme.typography.titleLarge)
                    Text("Este equipo tiene una restricción administrativa de CREDIXCEL.", modifier = Modifier.padding(top = 18.dp))
                    Text("La liberación requiere una orden UNLOCK_DEVICE autenticada desde el panel.", modifier = Modifier.padding(top = 12.dp))""", """                    Text(prefs.lockMessageTitle, style = MaterialTheme.typography.titleLarge)
                    Text(prefs.lockMessageBody, modifier = Modifier.padding(top = 18.dp))
                    Text(prefs.lockMessageInstructions, modifier = Modifier.padding(top = 12.dp))""", 1)
if "prefs.lockMessageTitle" not in s:
    raise SystemExit("No se pudo conectar el mensaje a AdminLockScreen")
s = s.replace("""                                    prefs.token = response.deviceToken
                                    deviceId = response.deviceId""", """                                    prefs.token = response.deviceToken
                                    response.lockMessage?.let { prefs.saveLockMessage(it) }
                                    deviceId = response.deviceId""", 1)
s = s.replace("""                                    prefs.lastContractStatus = contract
                                    serverMessage = state.message.orEmpty()""", """                                    prefs.lastContractStatus = contract
                                    state.lockMessage?.let { prefs.saveLockMessage(it) }
                                    serverMessage = state.message.orEmpty()""", 1)
main.write_text(s)

service = root / "messaging/CredixcelMessagingService.kt"
s = service.read_text()
if "UPDATE_LOCK_MESSAGE" not in s:
    s = s.replace("""        val data = message.data
        val commandId = data["commandId"] ?: return""", """        val data = message.data
        val prefs = Prefs(applicationContext)
        if (data["action"] == "UPDATE_LOCK_MESSAGE") {
            val deviceId = prefs.deviceId ?: return
            if (data["deviceId"] != deviceId) return
            val deviceToken = prefs.token ?: return
            ioScope.launch {
                runCatching {
                    val state = api(prefs.serverUrl).sync(mapOf("deviceId" to deviceId, "deviceToken" to deviceToken))
                    state.lockMessage?.let { prefs.saveLockMessage(it) }
                    sendBroadcast(Intent(ACTION_CREDIXCEL_LOCK_MESSAGE_UPDATED).setPackage(packageName))
                }
            }
            return
        }
        val commandId = data["commandId"] ?: return""", 1)
    s = s.replace('const val ACTION_CREDIXCEL_COMMAND_PENDING = "com.credixcel.control.COMMAND_PENDING"', 'const val ACTION_CREDIXCEL_COMMAND_PENDING = "com.credixcel.control.COMMAND_PENDING"\nconst val ACTION_CREDIXCEL_LOCK_MESSAGE_UPDATED = "com.credixcel.control.LOCK_MESSAGE_UPDATED"', 1)

# Guarantee Prefs is declared at method scope immediately after the data map.
# Remove any prior declarations first so reruns remain idempotent.
lines = [line for line in s.splitlines() if line != "        val prefs = Prefs(applicationContext)"]
data_line = "        val data = message.data"
if lines.count(data_line) != 1:
    raise SystemExit("Se esperaba una única declaración 'val data = message.data' en onMessageReceived")
data_index = lines.index(data_line)
lines.insert(data_index + 1, "        val prefs = Prefs(applicationContext)")
s = "\n".join(lines) + "\n"
service.write_text(s)

s = main.read_text()
if "ACTION_CREDIXCEL_LOCK_MESSAGE_UPDATED" not in s:
    s = s.replace("""import com.credixcel.control.messaging.ACTION_CREDIXCEL_COMMAND_PENDING""", """import com.credixcel.control.messaging.ACTION_CREDIXCEL_COMMAND_PENDING
import com.credixcel.control.messaging.ACTION_CREDIXCEL_LOCK_MESSAGE_UPDATED""", 1)
    s = s.replace("""    private var commandReceiverRegistered = false
    private val commandReceiver""", """    private var commandReceiverRegistered = false
    private var lockMessageReceiverRegistered = false
    private var lockMessageRevision by mutableStateOf(0)
    private val lockMessageReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) { lockMessageRevision++ }
    }
    private val commandReceiver""", 1)
    s = s.replace("""            commandReceiverRegistered = true
        }
    }

    override fun onStop()""", """            commandReceiverRegistered = true
        }
        if (!lockMessageReceiverRegistered) {
            ContextCompat.registerReceiver(this, lockMessageReceiver, IntentFilter(ACTION_CREDIXCEL_LOCK_MESSAGE_UPDATED), ContextCompat.RECEIVER_NOT_EXPORTED)
            lockMessageReceiverRegistered = true
        }
    }

    override fun onStop()""", 1)
    s = s.replace("""            commandReceiverRegistered = false
        }
        super.onStop()""", """            commandReceiverRegistered = false
        }
        if (lockMessageReceiverRegistered) {
            unregisterReceiver(lockMessageReceiver)
            lockMessageReceiverRegistered = false
        }
        super.onStop()""", 1)
    s = s.replace("""    private fun AdminLockScreen() {
        MaterialTheme {""", """    private fun AdminLockScreen() {
        val currentRevision = lockMessageRevision
        MaterialTheme {""", 1)
    s = s.replace('                Column(Modifier.fillMaxSize().padding(28.dp), verticalArrangement = Arrangement.Center) {\n                    Text("CREDIXCEL CONTROL"', '                Column(Modifier.fillMaxSize().padding(28.dp), verticalArrangement = Arrangement.Center) {\n                    @Suppress("UNUSED_VARIABLE") val revisionForRecomposition = currentRevision\n                    Text("CREDIXCEL CONTROL"', 1)
main.write_text(s)

print("Global lock message Android integration applied.")
