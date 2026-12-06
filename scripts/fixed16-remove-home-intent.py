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

ANDROID_URI = "http://schemas.android.com/apk/res/android"
ANDROID = "{" + ANDROID_URI + "}"
# Keep the canonical Android namespace prefix when ElementTree serializes the manifest.
ET.register_namespace("android", ANDROID_URI)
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

# Serialize to a temporary file, then validate the exact bytes before replacing the source.
tmp_manifest = manifest.with_suffix(".xml.tmp")
tree.write(tmp_manifest, encoding="utf-8", xml_declaration=True)
serialized = tmp_manifest.read_text(encoding="utf-8")
if 'xmlns:android="' + ANDROID_URI + '"' not in serialized:
    tmp_manifest.unlink(missing_ok=True)
    raise SystemExit("Serialized manifest is missing the android namespace declaration")
try:
    ET.parse(tmp_manifest)
except ET.ParseError as exc:
    tmp_manifest.unlink(missing_ok=True)
    raise SystemExit(f"Serialized manifest is not well-formed XML: {exc}")
check_root = ET.parse(tmp_manifest).getroot()
if check_root.tag != "manifest" or not any(
    k.startswith(ANDROID)
    for element in check_root.iter()
    for k in element.attrib
):
    tmp_manifest.unlink(missing_ok=True)
    raise SystemExit("Serialized manifest lost its Android namespace attributes")
tmp_manifest.replace(manifest)

build = gradle.read_text(encoding="utf-8")
if 'versionName = "1.3.6"' not in build or "versionCode = 37" not in build:
    raise SystemExit("Expected 1.3.6 / versionCode 37 before applying 1.3.7")
build = build.replace("versionCode = 37", "versionCode = 38", 1)
build = build.replace('versionName = "1.3.6"', 'versionName = "1.3.7"', 1)
gradle.write_text(build, encoding="utf-8")

print("PASS: Android namespace declaration preserved and XML round-trip validated")
print("PASS: removed only MainActivity MAIN+HOME intent-filter")
print("PASS: preserved MainActivity MAIN+LAUNCHER intent-filter")
print("PASS: versionName=1.3.7, versionCode=38")
