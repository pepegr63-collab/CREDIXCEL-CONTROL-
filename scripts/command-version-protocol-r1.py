#!/usr/bin/env python3
from pathlib import Path
import sys
root=Path(sys.argv[1])
base=root/"android/app/src/main/java/com/credixcel/control"
api=base/"network/Api.kt"; prefs=base/"data/Prefs.kt"; main=base/"MainActivity.kt"
def replace(path, old, new, label):
 s=path.read_text(encoding="utf-8")
 n=s.count(old)
 if n!=1: raise SystemExit(f"{label}: anchor count {n}, expected 1")
 path.write_text(s.replace(old,new,1),encoding="utf-8")
replace(api,'''data class CommandClaimResponse(
    val commandId: String,
    val action: String
)''','''data class CommandClaimResponse(
    val commandId: String,
    val action: String,
    val commandVersion: Long
)''',"claim response model")
replace(prefs,'''    fun savePendingCommand(id: String, action: String): Boolean =
        p.edit().putString("pending_command_id", id).putString("pending_command_action", action).commit()

    fun clearPendingCommand() {
        p.edit().remove("pending_command_id").remove("pending_command_action").commit()
    }''','''    var pendingCommandVersion: Long
        get() = p.getLong("pending_command_version", 0L)
        set(value) { p.edit().putLong("pending_command_version", value).commit() }

    @Synchronized
    fun savePendingCommand(id: String, action: String, version: Long): Boolean {
        if (version <= 0L || version < pendingCommandVersion) return false
        return p.edit().putString("pending_command_id", id)
            .putString("pending_command_action", action)
            .putLong("pending_command_version", version).commit()
    }

    fun isPendingCommandCurrent(id: String, version: Long): Boolean =
        pendingCommandId == id && pendingCommandVersion == version

    fun clearPendingCommandIfCurrent(id: String, version: Long): Boolean {
        if (!isPendingCommandCurrent(id, version)) return false
        return p.edit().remove("pending_command_id").remove("pending_command_action")
            .remove("pending_command_version").commit()
    }

    fun clearPendingCommand() {
        p.edit().remove("pending_command_id").remove("pending_command_action")
            .remove("pending_command_version").commit()
    }''',"versioned pending prefs")
replace(main,'''        val commandId = prefs.pendingCommandId ?: return
        val action = prefs.pendingCommandAction ?: return
        commandProcessing = true''','''        val commandId = prefs.pendingCommandId ?: return
        val action = prefs.pendingCommandAction ?: return
        val commandVersion = prefs.pendingCommandVersion
        if (commandVersion <= 0L || !prefs.isPendingCommandCurrent(commandId, commandVersion)) return
        commandProcessing = true''',"MainActivity pending snapshot")
replace(main,'''            try {
                val (success, result) = when (action) {''','''            try {
                if (!prefs.isPendingCommandCurrent(commandId, commandVersion)) return@launch
                val (success, result) = when (action) {''',"before command execution")
replace(main,'''                val acknowledged = withContext(Dispatchers.IO) {''','''                if (!prefs.isPendingCommandCurrent(commandId, commandVersion)) {
                    BootTrace.record(this@MainActivity, "COMMAND_SUPERSEDED_BEFORE_ACK version=$commandVersion")
                    return@launch
                }
                val acknowledged = withContext(Dispatchers.IO) {''',"before terminal ACK")
replace(main,'''                if (acknowledged) {
                    prefs.clearPendingCommand()''','''                if (acknowledged) {
                    prefs.clearPendingCommandIfCurrent(commandId, commandVersion)''',"conditional pending clear")
replace(main,'''            } finally {
                commandProcessing = false
            }
        }
    }

    /**
     * Leave CREDIXCEL''','''            } finally {
                commandProcessing = false
                if (prefs.pendingCommandId != null &&
                    !prefs.isPendingCommandCurrent(commandId, commandVersion)) processPendingCommand()
            }
        }
    }

    /**
     * Leave CREDIXCEL''',"process newer pending after completion")
print("PASS: commandVersion model, monotonic pending storage, execution/ACK guards, conditional clear")
