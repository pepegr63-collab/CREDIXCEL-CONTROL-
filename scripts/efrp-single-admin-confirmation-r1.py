#!/usr/bin/env python3
"""EFRP: enforce exactly one admin account and report Android policy read-back."""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    raise SystemExit("usage: efrp-single-admin-confirmation-r1.py PROJECT_DIR")
root = Path(sys.argv[1])

def replace_once(path, old, new, label):
    s = path.read_text(encoding="utf-8")
    n = s.count(old)
    if n != 1:
        raise SystemExit(f"{label}: expected one anchor, found {n}")
    path.write_text(s.replace(old, new, 1), encoding="utf-8")

device = root / "android/app/src/main/java/com/credixcel/control/device/DeviceActions.kt"
replace_once(device,
'''        val normalizedAccounts = accountIds.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (enabled && (normalizedAccounts.isEmpty() || normalizedAccounts.any { !it.matches(Regex("[0-9]{10,30}")) })) return false
        val expectedAccounts = if (enabled) normalizedAccounts.toSet() else emptySet()
''',
'''        // EFRP must contain exactly one valid CREDIXCEL administrative Google account.
        val normalizedAccounts = accountIds.map { it.trim() }
        if (enabled && (normalizedAccounts.size != 1 ||
                normalizedAccounts.any { !it.matches(Regex("[0-9]{10,30}")) })) return false
        if (!enabled && normalizedAccounts.isNotEmpty()) return false
        val expectedAccounts = if (enabled) setOf(normalizedAccounts.single()) else emptySet()
''', "Android single-account guard")

api = root / "android/app/src/main/java/com/credixcel/control/network/Api.kt"
dto = '''@Serializable
data class EfrpConfigResponse(
    val configured: Boolean = false,
    val enabled: Boolean = false,
    val accounts: List<String> = emptyList(),
    val error: String? = null
)
'''
replace_once(api, dto, dto + '''
@Serializable
data class com.credixcel.control.network.EfrpPolicyAckRequest(
    val deviceId: String,
    val deviceToken: String,
    val androidId: String,
    val enabled: Boolean,
    val accountCount: Int,
    val applied: Boolean
)

@Serializable
data class EfrpPolicyAckResponse(
    val accepted: Boolean = false,
    val applied: Boolean = false
)
''', "EFRP ACK DTO")
endpoint = '''    @POST("/api/device/efrp/config")
    suspend fun efrpConfig(@Body body: EfrpConfigRequest): EfrpConfigResponse
'''
replace_once(api, endpoint, endpoint + '''
    @POST("/api/device/efrp/ack")
    suspend fun efrpPolicyAck(@Body body: EfrpPolicyAckRequest): EfrpPolicyAckResponse
''', "EFRP ACK API")

main = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
replace_once(main,
'''                                        if (policy.configured && policy.enabled && policy.accounts.isNotEmpty()) {
                                            val applied = DeviceActions.applyFrpPolicy(this@MainActivity, true, policy.accounts)
                                            info = if (applied) "Enrolamiento confirmado. EFRP confirmada por Android."
                                                else "Enrolamiento confirmado; Android no confirmó la política EFRP."
                                        } else {
''',
'''                                        if (policy.configured && policy.enabled) {
                                            val applied = DeviceActions.applyFrpPolicy(this@MainActivity, true, policy.accounts)
                                            val ack = buildApi(server).efrpPolicyAck(
                                                com.credixcel.control.network.EfrpPolicyAckRequest(response.deviceId, response.deviceToken, androidId,
                                                    true, policy.accounts.size, applied)
                                            )
                                            info = if (applied && ack.accepted && ack.applied)
                                                "Enrolamiento confirmado. EFRP administrativa (1 cuenta) verificada por Android."
                                            else "Enrolamiento confirmado; EFRP rechazada o no verificada. Revisa la cuenta administrativa del servidor."
                                        } else {
''', "EFRP enrollment ACK")
replace_once(main,
'''                                        if (policy.configured && policy.enabled && policy.accounts.isNotEmpty()) {
                                            val applied = DeviceActions.applyFrpPolicy(this@MainActivity, true, policy.accounts)
                                            if (applied) info = "EFRP_SERVER_POLICY_APPLIED: protección FRP confirmada por Android."
                                            else info = "Sincronización correcta; Android no pudo confirmar la política EFRP."
                                        } else if (!policy.configured) {
''',
'''                                        if (policy.configured && policy.enabled) {
                                            val applied = DeviceActions.applyFrpPolicy(this@MainActivity, true, policy.accounts)
                                            val ack = buildApi(server).efrpPolicyAck(
                                                com.credixcel.control.network.EfrpPolicyAckRequest(id, token, androidId, true, policy.accounts.size, applied)
                                            )
                                            if (applied && ack.accepted && ack.applied)
                                                info = "EFRP_SERVER_POLICY_APPLIED: una cuenta administrativa confirmada por Android."
                                            else info = "Sincronización correcta; EFRP no verificada. Revisa la cuenta administrativa."
                                        } else if (!policy.configured) {
''', "EFRP sync ACK")
print("EFRP single-admin Android guard and privacy-preserving Android read-back ACK integrated.")
