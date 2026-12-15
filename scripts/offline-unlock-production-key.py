from pathlib import Path
import base64
import hashlib
import re
import sys

root = Path(sys.argv[1])
main = root / "android/app/src/main/java/com/credixcel/control/MainActivity.kt"
gradle = root / "android/app/build.gradle.kts"

old_key = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA7JQg+jo38diStn3+Xmw1ATBNIwBIm76c3A8OUJy7jXx2Z7teGTU/3cE7eD69bdvBQhPiNBgZyKcnD6XCIJ9kfgRSd3chboMfXsYC6pBEa4p3VNcZwtuPhQMz0JiB0M+zKFu5IefHS206ojxdJrx2daGIQ2ojh7IMlR905oRcXXMPeacRUY2ogMEcjkZFpaw8Np9BH6YGLT/MXltOjazXDHT+QTXlJVjr21pxc95GcADYn78cFqAFzwDwvnMlmgjNUNInM/nrpJCaaz6adABjZHWD+l24NYs42CXY1fgCpjti1iYplVMhJ4vy+xtCOTSFiflr+djRPH6x3rIX7ZPkhQIDAQAB"
new_key = "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqI1GhvHW7gabxG0HskRuWJJjc9UhNtBy+6YqQRutix0H8yecN3UEBJOFapvdf+I6skBAdHdEG65j1iSxbKaTnuGnqmplkxN1Maty4B4USUTPOHfhFDO0eapHEZIACHy1108PLPdCBoxLdbqhCC70iMaBTc2mVyKqu0rpj+9GxPkIAvmi8cIV7fiSP/gSZKOUHzlhxTO4Cd4t8sxMjdoBS7RqT4C75mvU0IFHsdQta1cOQQrJi7V5sxq9KpEeumYqDsQ/b7r60OUdkSE7Rficd0iAQ8A3LNNl+xll/XjE6P6ccRP2k3xcvrAEIWZ+oLr7s37SWAv2+fDECp06qOWRLQIDAQAB"
expected_fingerprint = "697dac677d1da877968b0fd21286c2a7586ff8d0e68df41071a172d271f2d024"

der = base64.b64decode(new_key, validate=True)
fingerprint = hashlib.sha256(der).hexdigest()
if fingerprint != expected_fingerprint:
    raise SystemExit("Fingerprint de la clave pública de producción inesperado.")

source = main.read_text(encoding="utf-8")
if source.count(old_key) != 1:
    raise SystemExit(f"Se esperaba exactamente una clave pública staging en MainActivity.kt; encontradas: {source.count(old_key)}")
if new_key in source:
    raise SystemExit("La clave pública de producción ya está presente; no se hará una sustitución ambigua.")
source = source.replace(old_key, new_key, 1)
main.write_text(source, encoding="utf-8")

g = gradle.read_text(encoding="utf-8")
g, c1 = re.subn(r'(?m)^(\s*versionCode\s*=\s*)71\s*$', r'\g<1>72', g, count=1)
g, c2 = re.subn(r'(?m)^(\s*versionName\s*=\s*)"1\.4\.11-offline-unlock-r4"\s*$', r'\g<1>"1.4.11-offline-unlock-r5-prodkey"', g, count=1)
if c1 != 1 or c2 != 1:
    raise SystemExit(f"Versión base inesperada: versionCode={c1}, versionName={c2}")
gradle.write_text(g, encoding="utf-8")

print("PASS: APK configurada con clave pública exclusiva de producción.")
print("Production key branch: isolated r5; no production deploy.")
print("Public-key SHA-256 fingerprint: " + fingerprint)
print("versionCode=72 versionName=1.4.11-offline-unlock-r5-prodkey")
