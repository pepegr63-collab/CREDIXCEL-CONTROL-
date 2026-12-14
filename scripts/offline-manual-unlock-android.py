from pathlib import Path
import sys
import re
root=Path(sys.argv[1]); base=root/"android/app/src/main/java/com/credixcel/control"
PUB="MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA7JQg+jo38diStn3+Xmw1ATBNIwBIm76c3A8OUJy7jXx2Z7teGTU/3cE7eD69bdvBQhPiNBgZyKcnD6XCIJ9kfgRSd3chboMfXsYC6pBEa4p3VNcZwtuPhQMz0JiB0M+zKFu5IefHS206ojxdJrx2daGIQ2ojh7IMlR905oRcXXMPeacRUY2ogMEcjkZFpaw8Np9BH6YGLT/MXltOjazXDHT+QTXlJVjr21pxc95GcADYn78cFqAFzwDwvnMlmgjNUNInM/nrpJCaaz6adABjZHWD+l24NYs42CXY1fgCpjti1iYplVMhJ4vy+xtCOTSFiflr+djRPH6x3rIX7ZPkhQIDAQAB"
def edit(rel,fn):
 p=base/rel; old=p.read_text(); new=fn(old)
 if new==old: raise SystemExit("Patch base mismatch: "+rel)
 p.write_text(new)
def prefs(s):
 m='''    init {
        if (p.contains("protection_active")) {
            bootState.edit().putBoolean("protection_active", p.getBoolean("protection_active", false)).commit()
        }
    }
'''
 if "manualUnlockPendingSync" in s:return s
 return s.replace(m,m+'''
    var manualUnlockPendingSync: Boolean
        get() = p.getBoolean("manual_unlock_pending_sync", false)
        set(value) {
            p.edit().putBoolean("manual_unlock_pending_sync", value).commit()
            bootState.edit().putBoolean("manual_unlock_pending_sync", value).commit()
        }
    var pendingOfflineUnlockToken: String?
        get() = p.getString("pending_offline_unlock_token", null)
        set(value) { if (value.isNullOrBlank()) p.edit().remove("pending_offline_unlock_token").commit()
                     else p.edit().putString("pending_offline_unlock_token", value).commit() }
''',1)
edit("data/Prefs.kt",prefs)
def api(s):
 if "OfflineUnlockRedeemRequest" not in s:
  s=s.replace("interface CredixcelApi {",'''@Serializable
data class OfflineUnlockRedeemRequest(val deviceId:String,val deviceToken:String,val token:String,val androidId:String)
@Serializable
data class OfflineUnlockRedeemResponse(val accepted:Boolean,val idempotent:Boolean=false,val contractActive:Boolean=false,val deviceStatus:String,val message:String?=null)
interface CredixcelApi {''',1)
 if "/api/device/offline-unlock/redeem" not in s:
  s=s.replace('    @POST("/api/device/orders/ack")','''    @POST("/api/device/offline-unlock/redeem")
    suspend fun redeemOfflineUnlock(@Body body: OfflineUnlockRedeemRequest): OfflineUnlockRedeemResponse
    @POST("/api/device/orders/ack")''',1)
 return s
edit("network/Api.kt",api)
def actions(s):
 return s.replace('if (reason != "authenticated_UNLOCK_DEVICE") {','if (reason != "authenticated_UNLOCK_DEVICE" && reason != "signed_OFFLINE_MANUAL_AUTHORIZATION") {',1)
edit("device/DeviceActions.kt",actions)
def boot(s):
 s=s.replace('''        val managedHome = ComponentName(
''','''        val bootState = context.createDeviceProtectedStorageContext().getSharedPreferences("credixcel_boot_state", Context.MODE_PRIVATE)
        if (bootState.getBoolean("manual_unlock_pending_sync", false)) {
            BootTrace.record(context, "BOOT_RECOVERY_SKIPPED_PENDING_OFFLINE_UNLOCK_SYNC")
            return
        }
        val managedHome = ComponentName(
''',1)
 s=s.replace('''        val protected = state.getBoolean("protection_active", false)
''','''        val protected = state.getBoolean("protection_active", false)
        val manualUnlockPending = state.getBoolean("manual_unlock_pending_sync", false)
''',1)
 s=s.replace('''        trace("LOCKED_BOOT_COMPLETED_ENTER protectionMarker=$protected aliasEnabled=$before")
        if (!protected) {
''','''        trace("LOCKED_BOOT_COMPLETED_ENTER protectionMarker=$protected manualUnlockPending=$manualUnlockPending aliasEnabled=$before")
        if (manualUnlockPending) {
            if (before) context.packageManager.setComponentEnabledSetting(alias, PackageManager.COMPONENT_ENABLED_STATE_DISABLED, PackageManager.DONT_KILL_APP)
            trace("DIRECT_BOOT_SKIP_KIOSK_PENDING_OFFLINE_UNLOCK_SYNC")
            return
        }
        if (!protected) {
''',1)
 return s
edit("boot/CredixcelBootReceiver.kt",boot)
def main(s):

 # Retry synchronization automatically as soon as Android reports a usable default network.
 if "import android.net.ConnectivityManager" not in s:
  s=s.replace("import android.util.Log\n","import android.util.Log\nimport android.net.ConnectivityManager\nimport android.net.Network\n",1)
 field='''    private var commandReceiverRegistered = false
'''
 if field in s and "offlineUnlockNetworkCallback" not in s:
  s=s.replace(field,field+'''    private var offlineUnlockSyncInProgress = false
    private var offlineUnlockNetworkCallbackRegistered = false
    private val offlineUnlockNetworkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            if (::prefs.isInitialized && prefs.manualUnlockPendingSync) syncPendingOfflineUnlock()
        }
    }
''',1)
 start='''    override fun onStart() {
        super.onStart()
'''
 if start in s and "registerDefaultNetworkCallback(offlineUnlockNetworkCallback)" not in s:
  s=s.replace(start,start+'''        if (!offlineUnlockNetworkCallbackRegistered) {
            runCatching {
                getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(offlineUnlockNetworkCallback)
                offlineUnlockNetworkCallbackRegistered = true
            }.onFailure { Log.w("CREDIXCEL-OFFLINE-UNLOCK", "Network callback registration failed", it) }
        }
        if (::prefs.isInitialized && prefs.manualUnlockPendingSync) syncPendingOfflineUnlock()
''',1)
 stop='''    override fun onStop() {
'''
 if stop in s and "unregisterNetworkCallback(offlineUnlockNetworkCallback)" not in s:
  s=s.replace(stop,stop+'''        if (offlineUnlockNetworkCallbackRegistered) {
            runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(offlineUnlockNetworkCallback) }
            offlineUnlockNetworkCallbackRegistered = false
        }
''',1)
 old='''    private fun syncPendingOfflineUnlock() {
        if(!::prefs.isInitialized || !prefs.manualUnlockPendingSync ||
            prefs.pendingOfflineUnlockToken.isNullOrBlank() || offlineUnlockSyncInProgress) return
        offlineUnlockSyncInProgress = true
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val did=prefs.deviceId ?: return@launch
                val dt=prefs.token ?: return@launch
                val aid=Settings.Secure.getString(contentResolver,Settings.Secure.ANDROID_ID) ?: "unknown"
                val pendingToken=prefs.pendingOfflineUnlockToken ?: return@launch
                val response=buildApi(prefs.serverUrl).redeemOfflineUnlock(
                    com.credixcel.control.network.OfflineUnlockRedeemRequest(did,dt,pendingToken,aid))
                if(response.accepted) {
                    prefs.lastDeviceStatus=response.deviceStatus
                    prefs.lastContractStatus=if(response.contractActive) "ACTIVE" else "REVIEW_REQUIRED"
                    prefs.pendingOfflineUnlockToken=null
                    prefs.manualUnlockPendingSync=false
                    Log.i("CREDIXCEL-OFFLINE-UNLOCK","Pending offline authorization synchronized")
                }
            } catch(error: Exception) {
                Log.w("CREDIXCEL-OFFLINE-UNLOCK","Sync pending; retry on network return or app resume: "+error.message)
            } finally {
                offlineUnlockSyncInProgress = false
            }
        }
    }
'''
 new='''    private fun syncPendingOfflineUnlock() {
        if(!::prefs.isInitialized || !prefs.manualUnlockPendingSync ||
            prefs.pendingOfflineUnlockToken.isNullOrBlank() || offlineUnlockSyncInProgress) return
        offlineUnlockSyncInProgress = true
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val did=prefs.deviceId ?: return@launch
                val dt=prefs.token ?: return@launch
                val aid=Settings.Secure.getString(contentResolver,Settings.Secure.ANDROID_ID) ?: "unknown"
                val pendingToken=prefs.pendingOfflineUnlockToken ?: return@launch
                val response=buildApi(prefs.serverUrl).redeemOfflineUnlock(
                    com.credixcel.control.network.OfflineUnlockRedeemRequest(did,dt,pendingToken,aid))
                if(response.accepted) {
                    prefs.lastDeviceStatus=response.deviceStatus
                    prefs.lastContractStatus=if(response.contractActive) "ACTIVE" else "REVIEW_REQUIRED"
                    prefs.pendingOfflineUnlockToken=null
                    prefs.manualUnlockPendingSync=false
                    Log.i("CREDIXCEL-OFFLINE-UNLOCK","Pending offline authorization synchronized")
                }
            } catch(error: Exception) {
                Log.w("CREDIXCEL-OFFLINE-UNLOCK","Sync pending; retry on network return or app resume: "+error.message)
            } finally {
                offlineUnlockSyncInProgress = false
            }
        }
    }
'''

 s=s.replace(old,new,1)




 imp="import android.util.Base64\nimport org.json.JSONObject\nimport java.security.KeyFactory\nimport java.security.Signature\nimport java.security.spec.X509EncodedKeySpec\n"
 if "import android.util.Base64" not in s:s=s.replace("import android.util.Log\n","import android.util.Log\n"+imp,1)
 s=s.replace("if (prefs.protectionActive && !releaseInProgress) {",'''if (prefs.manualUnlockPendingSync) {
            lockScreenVisible=false; lockPendingVisible=false; connectivityScreenVisible=false
            if (!prefs.pendingOfflineUnlockToken.isNullOrBlank()) syncPendingOfflineUnlock()
        } else if (prefs.protectionActive && !releaseInProgress) {''',1)
 s=s.replace("if (bootStateValidationAttempted || bootStateValidationInProgress || !::prefs.isInitialized) return","if (prefs.manualUnlockPendingSync || bootStateValidationAttempted || bootStateValidationInProgress || !::prefs.isInitialized) return",1)
 old='''                    Text(prefs.lockMessageInstructions, modifier = Modifier.padding(top = 12.dp))
                    Text("La conectividad se administra desde una pantalla limitada. Los demás controles del sistema permanecen restringidos.", modifier = Modifier.padding(top = 12.dp), style = MaterialTheme.typography.bodySmall)
'''
 new='''                    Text(prefs.lockMessageInstructions, modifier = Modifier.padding(top = 12.dp))
                    var offlineAuthorization by remember { mutableStateOf("") }
                    var offlineUnlockMessage by remember { mutableStateOf("") }
                    OutlinedTextField(value=offlineAuthorization,onValueChange={offlineAuthorization=it},label={Text("Autorización firmada para este equipo")},supportingText={Text("Pega el texto completo del panel. Funciona sin internet.")},modifier=Modifier.fillMaxWidth().padding(top=18.dp),minLines=3)
                    Button(onClick={ lifecycleScope.launch { offlineUnlockMessage=runCatching { releaseWithOfflineAuthorization(offlineAuthorization.trim()) }.getOrElse { "Error: "+(it.message ?: "validación fallida") } } },enabled=offlineAuthorization.isNotBlank(),modifier=Modifier.fillMaxWidth().padding(top=8.dp)){Text("Desbloquear sin conexión")}
                    if(offlineUnlockMessage.isNotBlank()) Text(offlineUnlockMessage,modifier=Modifier.padding(top=8.dp))
                    Text("La conectividad se administra desde una pantalla limitada. Los demás controles del sistema permanecen restringidos.", modifier = Modifier.padding(top = 12.dp), style = MaterialTheme.typography.bodySmall)
'''
 if old not in s:raise SystemExit("AdminLockScreen anchor mismatch")
 s=s.replace(old,new,1)
 anchor="    private suspend fun activateKiosk(): String {"
 helpers='''    private fun verifyOfflineAuthorization(raw:String): JSONObject {
        require(raw.length in 20..4096)
        val parts=raw.split("."); require(parts.size==2)
        val payloadBytes=java.util.Base64.getUrlDecoder().decode(parts[0])
        val sigBytes=java.util.Base64.getUrlDecoder().decode(parts[1])
        val keyBytes=Base64.decode("'''+PUB+'''",Base64.DEFAULT)
        val key=KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(keyBytes))
        val verifier=Signature.getInstance("SHA256withRSA"); verifier.initVerify(key); verifier.update(parts[0].toByteArray(Charsets.UTF_8))
        require(verifier.verify(sigBytes)) { "Firma no válida." }
        val p=JSONObject(String(payloadBytes,Charsets.UTF_8))
        require(p.optInt("v")==1 && p.optString("iss")=="CREDIXCEL-Control" && p.optString("aud")=="CREDIXCEL-Android")
        require(p.optString("deviceId")==prefs.deviceId && p.optString("jti").isNotBlank() && p.optString("lockCommandId").isNotBlank())
        val now=System.currentTimeMillis()
        val issued=p.optLong("issuedAt",0L)
        require(issued>0L && issued<=now+300000L) { "Fecha de autorización inválida." }
        require(now-issued<=30L*60L*1000L) { "La autorización venció; solicita una nueva al administrador." }
        return p
    }
    private suspend fun releaseWithOfflineAuthorization(raw:String):String {
        if(!DeviceActions.isDeviceOwner(this)) return "Device Owner no está activo."
        verifyOfflineAuthorization(raw)
        prefs.pendingOfflineUnlockToken=raw; prefs.manualUnlockPendingSync=true; prefs.protectionActive=false
        releaseInProgress=true
        try {
            if(!DeviceActions.clearKioskConfiguration(this,"signed_OFFLINE_MANUAL_AUTHORIZATION")) {
                prefs.protectionActive=true; prefs.manualUnlockPendingSync=false; prefs.pendingOfflineUnlockToken=null
                return "Android no confirmó la salida del modo protegido."
            }
            if(!DeviceActions.releaseFinancingProtection(this)) {
                DeviceActions.configureKiosk(this); DeviceActions.applyFinancingProtection(this)
                prefs.protectionActive=true; prefs.manualUnlockPendingSync=false; prefs.pendingOfflineUnlockToken=null
                return "No se pudieron retirar todas las restricciones administrativas; se restauró la protección."
            }
            runCatching { if(getSystemService(ActivityManager::class.java).lockTaskModeState!=ActivityManager.LOCK_TASK_MODE_NONE) stopLockTask() }
            var stopped=false
            repeat(40) { if(getSystemService(ActivityManager::class.java).lockTaskModeState==ActivityManager.LOCK_TASK_MODE_NONE) stopped=true; if(!stopped) delay(100) }
            if(!stopped) {
                DeviceActions.configureKiosk(this); DeviceActions.applyFinancingProtection(this)
                prefs.protectionActive=true; prefs.manualUnlockPendingSync=false; prefs.pendingOfflineUnlockToken=null
                return "Android no confirmó el desbloqueo; se restauró la protección."
            }
            lockScreenVisible=false; lockPendingVisible=false; connectivityScreenVisible=false
            syncPendingOfflineUnlock()
            return "Autorización válida. Equipo desbloqueado sin conexión; sincronización con el panel pendiente."
        } finally { releaseInProgress=false }
    }
    private fun syncPendingOfflineUnlock() {
        if(!::prefs.isInitialized || !prefs.manualUnlockPendingSync || prefs.pendingOfflineUnlockToken.isNullOrBlank()) return
        lifecycleScope.launch(Dispatchers.IO) {
            val did=prefs.deviceId ?: return@launch; val dt=prefs.token ?: return@launch
            val aid=Settings.Secure.getString(contentResolver,Settings.Secure.ANDROID_ID) ?: "unknown"
            runCatching { buildApi(prefs.serverUrl).redeemOfflineUnlock(com.credixcel.control.network.OfflineUnlockRedeemRequest(did,dt,prefs.pendingOfflineUnlockToken!!,aid)) }
                .onSuccess { r -> if(r.accepted) { prefs.lastDeviceStatus=r.deviceStatus; prefs.lastContractStatus=if(r.contractActive) "ACTIVE" else "REVIEW_REQUIRED"; prefs.pendingOfflineUnlockToken=null; prefs.manualUnlockPendingSync=false } }
                .onFailure { Log.w("CREDIXCEL-OFFLINE-UNLOCK","Sync pending: "+it.message) }
        }
    }

'''
 if "private suspend fun releaseWithOfflineAuthorization" not in s:s=s.replace(anchor,helpers+anchor,1)
 return s
edit("MainActivity.kt",main)
g=root/"android/app/build.gradle.kts"; t=g.read_text()
if 'versionCode = 67' not in t or 'versionName = "1.4.10-r2"' not in t:raise SystemExit("Version base mismatch")
t=t.replace("versionCode = 67","versionCode = 68",1).replace('versionName = "1.4.10-r2"','versionName = "1.4.11-offline-unlock-r1"',1);g.write_text(t)
print("PASS: 1.4.11-offline-unlock-r1 / 68")
