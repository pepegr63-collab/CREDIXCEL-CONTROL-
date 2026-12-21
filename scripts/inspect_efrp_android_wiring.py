#!/usr/bin/env python3
"""Print Android integration points needed to wire the isolated EFRP config endpoint."""
from pathlib import Path
import re

root = Path("buildsrc/CREDIXCEL-Control/android/app/src/main")
if not root.exists():
    root = Path("buildsrc/CREDIXCEL-Control")
patterns = re.compile(
    r"deviceToken|device_token|androidId|ANDROID_ID|deviceId|BASE_URL|HttpURLConnection|"
    r"OkHttp|Retrofit|SharedPreferences|DataStore|JSONObject|org\\.json|"
    r"enroll|sync|api/device",
    re.IGNORECASE,
)
extensions = {".kt", ".java", ".xml"}
hits = 0
for path in sorted(root.rglob("*")):
    if not path.is_file() or path.suffix not in extensions:
        continue
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (UnicodeDecodeError, OSError):
        continue
    matched = [i for i, line in enumerate(lines) if patterns.search(line)]
    if not matched:
        continue
    print("\\n=== EFRP_DISCOVERY_FILE:", path, "===")
    shown = set()
    for i in matched:
        for j in range(max(0, i-3), min(len(lines), i+4)):
            if j not in shown:
                print(f"{j+1}: {lines[j][:260]}")
                shown.add(j)
                hits += 1
                if hits >= 280:
                    print("EFRP_DISCOVERY_TRUNCATED=YES")
                    raise SystemExit(0)
print("EFRP_DISCOVERY_LINES=" + str(hits))
