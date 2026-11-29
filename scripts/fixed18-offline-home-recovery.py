#!/usr/bin/env python3
"""CREDIXCEL 1.3.9: offline boot through a conditionally enabled HOME alias."""
from pathlib import Path
import re, sys, xml.etree.ElementTree as ET

root=Path(sys.argv[1]).resolve()
base=root/"android/app/src/main"
manifest=base/"AndroidManifest.xml"
device=base/"java/com/credixcel/control/device/DeviceActions.kt"
boot=base/"java/com/credixcel/control/boot/CredixcelBootReceiver.kt"
gradle=root/"android/app/build.gradle.kts"

# Dedicated HOME alias: Android launches it as HOME after reboot, but normal
# launcher resolution is unaffected while the alias is disabled.
ET.register_namespace("android","http://schemas.android.com/apk/res/android")
A="{http://schemas.android.com/apk/res/android}"
tree=ET.parse(manifest); m=tree.getroot(); app=m.find("application")
if app is None: raise SystemExit("Manifest application missing")
alias_name=".ManagedHomeAlias"
aliases=[x for x in app.findall("activity-alias") if x.get(A+"name")==alias_name]
if not aliases:
    alias=ET.SubElement(app,"activity-alias",{
        A+"name":alias_name, A+"targetActivity":".MainActivity",
        A+"enabled":"false", A+"exported":"true", A+"launchMode":"singleTask"
    })
    filt=ET.SubElement(alias,"intent-filter")
    ET.SubElement(filt,"action",{A+"name":"android.intent.action.MAIN"})
    ET.SubElement(filt,"category",{A+"name":"android.intent.category.HOME"})
    ET.SubElement(filt,"category",{A+"name":"android.intent.category.DEFAULT"})
tmp=manifest.with_suffix(".xml.tmp")
tree.write(tmp,encoding="utf-8",xml_declaration=True); ET.parse(tmp); tmp.replace(manifest)

s=device.read_text(encoding="utf-8")
needle='''            manager.setLockTaskPackages(admin(context), arrayOf(context.packageName))

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P)'''
repl='''            manager.setLockTaskPackages(admin(context), arrayOf(context.packageName))
            val managedHome = ComponentName(context, context.packageName + ".ManagedHomeAlias")
            manager.setApplicationEnabledSetting(
                managedHome.packageName + "/" + managedHome.className,
                android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED,
                android.content.pm.PackageManager.DONT_KILL_APP
            )

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P)'''
if needle not in s: raise SystemExit("DeviceActions configureKiosk insertion point missing")
s=s.replace(needle,repl,1)
s=s.replace('''                ComponentName(context, MainActivity::class.java)
            )''','''                managedHome
            )''',1)
needle2='''            manager.clearPackagePersistentPreferredActivities(admin(context), context.packageName)
            manager.setLockTaskPackages(admin(context), emptyArray<String>())'''
repl2='''            manager.clearPackagePersistentPreferredActivities(admin(context), context.packageName)
            val managedHome = ComponentName(context, context.packageName + ".ManagedHomeAlias")
            manager.setApplicationEnabledSetting(
                managedHome.packageName + "/" + managedHome.className,
                android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                android.content.pm.PackageManager.DONT_KILL_APP
            )
            manager.setLockTaskPackages(admin(context), emptyArray<String>())'''
if needle2 not in s: raise SystemExit("DeviceActions clearKiosk insertion point missing")
s=s.replace(needle2,repl2,1)
device.write_text(s,encoding="utf-8")

# Boot receiver does no network call and never starts an Activity from background.
boot.parent.mkdir(parents=True,exist_ok=True)
boot.write_text(r'''package com.credixcel.control.boot

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.credixcel.control.data.Prefs
import com.credixcel.control.device.DeviceActions

class CredixcelBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        val app = context.applicationContext
        val prefs = Prefs(app)
        if (!prefs.protectionActive) {
            Log.i(TAG, "Boot: no locally persisted protection; normal HOME remains active")
            return
        }
        // Fail closed locally: network is deliberately not consulted at boot.
        // Enabling the dedicated HOME alias lets Android launch MainActivity itself.
        val ready = DeviceActions.isDeviceOwner(app) &&
            DeviceActions.configureKiosk(app) &&
            DeviceActions.isLockTaskPermitted(app) &&
            DeviceActions.applyFinancingProtection(app)
        Log.i(TAG, if (ready) "Boot: offline-capable managed HOME prepared" else "Boot: local protection retained; policy setup failed")
    }
    companion object { private const val TAG = "CredixcelBoot" }
}
''',encoding="utf-8")

g=gradle.read_text(encoding="utf-8")
if 'versionName = "1.3.8"' not in g or "versionCode = 39" not in g:
    raise SystemExit("Expected base version 1.3.8/code 39")
g=g.replace('versionName = "1.3.8"','versionName = "1.3.9"',1).replace("versionCode = 39","versionCode = 40",1)
gradle.write_text(g,encoding="utf-8")
print("PASS: dedicated disabled-by-default HOME alias; offline BOOT_COMPLETED policy setup; version 1.3.9/code 40")
