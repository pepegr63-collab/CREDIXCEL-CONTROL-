#!/usr/bin/env python3
"""Add read-only HOME/boot diagnostics to the known-good CREDIXCEL 1.4.9-r2 build."""
from pathlib import Path
import sys

root = Path(sys.argv[1])
base = root / "android/app/src/main/java/com/credixcel/control"
device_file = base / "device/DeviceActions.kt"
boot_file = base / "boot/CredixcelBootReceiver.kt"
gradle_file = root / "android/app/build.gradle.kts"

device = device_file.read_text(encoding="utf-8")
if "CREDIXCEL-HOME-DIAG" not in device:
    marker = "manager.addPersistentPreferredActivity(admin(context), homeFilter, managedHome)"
    if marker not in device:
        raise SystemExit("No se encontró el registro persistente HOME; no se modifica el archivo.")
    diagnostic = marker + '''
            val homeComponentState = context.packageManager.getComponentEnabledSetting(managedHome)
            val homeIntent = Intent(Intent.ACTION_MAIN).apply {
                addCategory(Intent.CATEGORY_HOME)
                addCategory(Intent.CATEGORY_DEFAULT)
            }
            val resolvedHome = context.packageManager.resolveActivity(
                homeIntent,
                android.content.pm.PackageManager.MATCH_DEFAULT_ONLY
            )?.activityInfo?.let { info -> ComponentName(info.packageName, info.name) }
            android.util.Log.i(
                "CREDIXCEL-HOME-DIAG",
                "configureKiosk alias=$managedHome aliasState=$homeComponentState " +
                    "resolvedHome=$resolvedHome lockTaskPermitted=" +
                    manager.isLockTaskPermitted(context.packageName)
            )'''
    device = device.replace(marker, diagnostic, 1)
device_file.write_text(device, encoding="utf-8")

boot = boot_file.read_text(encoding="utf-8")
if "CREDIXCEL-HOME-DIAG" not in boot:
    marker = '                val prefs = Prefs(app)'
    if marker not in boot:
        raise SystemExit("No se encontró la lectura de preferencias del receptor de arranque.")
    diagnostic = marker + '''
                val alias = android.content.ComponentName(app, app.packageName + ".ManagedHomeAlias")
                val aliasState = app.packageManager.getComponentEnabledSetting(alias)
                val homeIntent = Intent(Intent.ACTION_MAIN).apply {
                    addCategory(Intent.CATEGORY_HOME)
                    addCategory(Intent.CATEGORY_DEFAULT)
                }
                val resolvedHome = app.packageManager.resolveActivity(
                    homeIntent,
                    android.content.pm.PackageManager.MATCH_DEFAULT_ONLY
                )?.activityInfo?.let { info ->
                    android.content.ComponentName(info.packageName, info.name)
                }
                Log.i(
                    "CREDIXCEL-HOME-DIAG",
                    "boot protectionActive=${prefs.protectionActive} aliasState=$aliasState " +
                        "resolvedHome=$resolvedHome alias=$alias"
                )'''
    boot = boot.replace(marker, diagnostic, 1)
boot_file.write_text(boot, encoding="utf-8")

gradle = gradle_file.read_text(encoding="utf-8")
if 'versionName = "1.4.9-r2"' in gradle and "versionCode = 50" in gradle:
    gradle = gradle.replace("versionCode = 50", "versionCode = 51", 1)
    gradle = gradle.replace('versionName = "1.4.9-r2"', 'versionName = "1.4.9-r3"', 1)
elif not ('versionName = "1.4.9-r3"' in gradle and "versionCode = 51" in gradle):
    raise SystemExit("La versión base no es 1.4.9-r2/code 50; se cancela para proteger el baseline.")
gradle_file.write_text(gradle, encoding="utf-8")
print("PASS: solo diagnóstico HOME/boot; sin cambios en bloqueo, desbloqueo, red ni políticas.")
print("PASS: versionName=1.4.9-r3 versionCode=51")
