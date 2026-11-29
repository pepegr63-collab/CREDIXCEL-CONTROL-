#!/usr/bin/env python3
"""Add authenticated, server-checked boot recovery for CREDIXCEL 1.3.8."""
from pathlib import Path
import sys, xml.etree.ElementTree as ET

root=Path(sys.argv[1]).resolve()
manifest=root/"android/app/src/main/AndroidManifest.xml"
gradle=root/"android/app/build.gradle.kts"
src=root/"android/app/src/main/java/com/credixcel/control/boot"
src.mkdir(parents=True, exist_ok=True)
receiver=src/"CredixcelBootReceiver.kt"
receiver.write_text(r'''package com.credixcel.control.boot

import android.app.ActivityOptions
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import com.credixcel.control.MainActivity
import com.credixcel.control.data.Prefs
import com.credixcel.control.device.DeviceActions
import com.credixcel.control.network.CredixcelApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import okhttp3.OkHttpClient
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory
import okhttp3.MediaType.Companion.toMediaType
import java.util.concurrent.TimeUnit

class CredixcelBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        val app = context.applicationContext
        val prefs = Prefs(app)
        if (!prefs.protectionActive) return
        val pending = goAsync()
        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            try {
                val id = prefs.deviceId ?: return@launch
                val token = prefs.token ?: return@launch
                // Never relock from a stale local flag alone: confirm LOCKED with the server.
                val state = api(prefs.serverUrl).sync(mapOf("deviceId" to id, "deviceToken" to token))
                val device = state.status.trim().uppercase()
                prefs.lastDeviceStatus = device
                prefs.lastContractStatus = state.contractStatus?.trim()?.uppercase()
                if (device != "LOCKED") {
                    Log.i(TAG, "Boot recovery skipped: server device state=$device; local protection retained")
                    return@launch
                }
                if (!DeviceActions.isDeviceOwner(app) ||
                    !DeviceActions.configureKiosk(app) ||
                    !DeviceActions.isLockTaskPermitted(app) ||
                    !DeviceActions.applyFinancingProtection(app)) {
                    Log.e(TAG, "Boot recovery failed: Device Owner or kiosk policy validation failed")
                    return@launch
                }
                prefs.protectionActive = true
                val launch = Intent(app, MainActivity::class.java).addFlags(
                    Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
                )
                try {
                    val options = ActivityOptions.makeBasic()
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) options.setLockTaskEnabled(true)
                    app.startActivity(launch, options.toBundle())
                    Log.i(TAG, "Boot recovery requested MainActivity with Lock Task")
                } catch (e: Exception) {
                    // Android may block background activity starts. Do not clear protection.
                    Log.e(TAG, "Android blocked automatic boot activity launch; protection remains pending", e)
                }
            } catch (e: Exception) {
                // Offline/auth errors are not release authorization. Preserve local protection.
                Log.e(TAG, "Boot recovery could not verify server state; protection retained", e)
            } finally {
                pending.finish()
            }
        }
    }

    private fun api(raw: String): CredixcelApi {
        val base = raw.trim().trimEnd('/')
        require(base.startsWith("https://", true))
        val json = Json { ignoreUnknownKeys = true }
        val client = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(20, TimeUnit.SECONDS)
            .callTimeout(30, TimeUnit.SECONDS)
            .build()
        return Retrofit.Builder().baseUrl("$base/")
            .client(client)
            .addConverterFactory(json.asConverterFactory("application/json".toMediaType()))
            .build().create(CredixcelApi::class.java)
    }

    companion object { private const val TAG = "CredixcelBoot" }
}
''', encoding="utf-8")
# Manifest permission and receiver declaration, preserve existing XML.
ET.register_namespace("android","http://schemas.android.com/apk/res/android")
A="{http://schemas.android.com/apk/res/android}"
tree=ET.parse(manifest); m=tree.getroot(); app=m.find("application")
if app is None: raise SystemExit("Manifest application missing")
if not any(p.get(A+"name")=="android.permission.RECEIVE_BOOT_COMPLETED" for p in m.findall("uses-permission")):
    import xml.etree.ElementTree as ET2
    perm=ET2.Element("uses-permission",{A+"name":"android.permission.RECEIVE_BOOT_COMPLETED"})
    m.insert(0,perm)
if not any(r.get(A+"name")==".boot.CredixcelBootReceiver" for r in app.findall("receiver")):
    r=ET.SubElement(app,"receiver",{A+"name":".boot.CredixcelBootReceiver",A+"enabled":"true",A+"exported":"true"})
    f=ET.SubElement(r,"intent-filter")
    ET.SubElement(f,"action",{A+"name":"android.intent.action.BOOT_COMPLETED"})
tmp=manifest.with_suffix(".xml.tmp"); tree.write(tmp,encoding="utf-8",xml_declaration=True); ET.parse(tmp); tmp.replace(manifest)
g=gradle.read_text(encoding="utf-8")
if 'versionName = "1.3.7"' not in g or "versionCode = 38" not in g: raise SystemExit("Expected base version 1.3.7/code 38")
g=g.replace('versionName = "1.3.7"','versionName = "1.3.8"',1).replace("versionCode = 38","versionCode = 39",1)
gradle.write_text(g,encoding="utf-8")
print("PASS: BOOT_COMPLETED receiver + server-confirmed LOCKED recovery + version 1.3.8/code 39")
