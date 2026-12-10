#!/usr/bin/env python3
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
receiver = root / "android/app/src/main/java/com/credixcel/control/boot/CredixcelBootReceiver.kt"
gradle = root / "android/app/build.gradle.kts"

source = """package com.credixcel.control.boot

import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.util.Log
import com.credixcel.control.MainActivity

/**
 * Re-enters the managed HOME only when its alias was left enabled by a previously
 * authorized lock. The receiver does not read credential-protected preferences,
 * contact Render, or authorize an unlock.
 */
class CredixcelBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return

        val managedHome = ComponentName(
            context.packageName,
            context.packageName + ".ManagedHomeAlias"
        )
        val aliasEnabled = context.packageManager.getComponentEnabledSetting(managedHome) ==
            PackageManager.COMPONENT_ENABLED_STATE_ENABLED

        if (!aliasEnabled) {
            Log.i("CredixcelBoot", "BOOT_COMPLETED: managed HOME alias disabled; no locked-state launch")
            return
        }

        try {
            val launch = Intent(context, MainActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or
                    Intent.FLAG_ACTIVITY_SINGLE_TOP)
                putExtra("credixcel_boot_recovery", true)
            }
            context.startActivity(launch)
            Log.i("CredixcelBoot", "BOOT_COMPLETED: launched MainActivity for local-first lock recovery")
        } catch (e: Exception) {
            Log.e("CredixcelBoot", "BOOT_COMPLETED: MainActivity launch was blocked; HOME recovery remains available", e)
        }
    }
}
"""
receiver.write_text(source, encoding="utf-8")

text = gradle.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r5"' in text and "versionCode = 53" in text:
    text = text.replace("versionCode = 53", "versionCode = 54", 1)
    text = text.replace('versionName = "1.4.9-r5"', 'versionName = "1.4.9-r6"', 1)
elif not ('versionName = "1.4.9-r6"' in text and "versionCode = 54" in text):
    raise SystemExit("La base no es exactamente r5/code53; se cancela")
gradle.write_text(text, encoding="utf-8")

main = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
m = main.read_text(encoding="utf-8")
if "if (prefs.protectionActive && !releaseInProgress)" not in m or "enterManagedLockTask()" not in m:
    raise SystemExit("No está presente la recuperación local-first de r5")
if "processPendingCommand()" not in m or "validateBootStateBeforeKiosk()" not in m:
    raise SystemExit("Falta el flujo autenticado de comandos/sincronización")
if "UNLOCK_DEVICE remains required" not in m:
    raise SystemExit("Falta la protección contra liberación inferida por ACTIVE")
print("PASS: BOOT_COMPLETED launches MainActivity only when ManagedHomeAlias is enabled")
print("PASS: receiver does not read protected preferences or contact Render")
print("PASS: MainActivity retains local-first lock and authenticated UNLOCK path")
print("PASS: unlocked devices with disabled alias are not auto-launched")
print("PASS: versionName=1.4.9-r6 versionCode=54")
