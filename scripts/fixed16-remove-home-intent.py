#!/usr/bin/env python3
"""Remove CREDIXCEL's HOME resolver entry while preserving its launcher entry."""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

root = Path(sys.argv[1]).resolve()
manifest = root / "android/app/src/main/AndroidManifest.xml"
gradle = root / "android/app/build.gradle.kts"
if not manifest.is_file() or not gradle.is_file():
    raise SystemExit("Missing AndroidManifest.xml or app/build.gradle.kts")

ANDROID = "{http://schemas.android.com/apk/res/android}"
tree = ET.parse(manifest)
app = tree.getroot().find("application")
if app is None:
    raise SystemExit("Manifest has no application element")

main = None
removed = 0
for activity in app.findall("activity"):
    if activity.get(ANDROID + "name") in (".MainActivity", "com.credixcel.control.MainActivity"):
        main = activity
        for filt in list(activity.findall("intent-filter")):
            actions = {n.get(ANDROID + "name") for n in filt.findall("action")}
            cats = {n.get(ANDROID + "name") for n in filt.findall("category")}
            if "android.intent.action.MAIN" in actions and "android.intent.category.HOME" in cats:
                activity.remove(filt)
                removed += 1

if main is None or removed != 1:
    raise SystemExit(f"Expected exactly one MainActivity MAIN+HOME filter; removed={removed}")

remaining = []
for filt in main.findall("intent-filter"):
    actions = {n.get(ANDROID + "name") for n in filt.findall("action")}
    cats = {n.get(ANDROID + "name") for n in filt.findall("category")}
    remaining.append((actions, cats))
if not any("android.intent.action.MAIN" in a and "android.intent.category.LAUNCHER" in c for a, c in remaining):
    raise SystemExit("MainActivity LAUNCHER filter was not preserved")
if any("android.intent.action.MAIN" in a and "android.intent.category.HOME" in c for a, c in remaining):
    raise SystemExit("MainActivity still declares HOME")

tree.write(manifest, encoding="utf-8", xml_declaration=True)

build = gradle.read_text(encoding="utf-8")
if 'versionName = "1.3.6"' not in build or "versionCode = 37" not in build:
    raise SystemExit("Expected 1.3.6 / versionCode 37 before applying 1.3.7")
build = build.replace("versionCode = 37", "versionCode = 38", 1)
build = build.replace('versionName = "1.3.6"', 'versionName = "1.3.7"', 1)
gradle.write_text(build, encoding="utf-8")

print("PASS: removed only MainActivity MAIN+HOME intent-filter")
print("PASS: preserved MainActivity MAIN+LAUNCHER intent-filter")
print("PASS: versionName=1.3.7, versionCode=38")
