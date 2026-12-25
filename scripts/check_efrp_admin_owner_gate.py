#!/usr/bin/env python3
"""Static security contract for administrator-gated EFRP delivery."""
from pathlib import Path
s = Path("server.js").read_text(encoding="utf-8")
checks = {
    "admin_route_uses_auth_middleware": "app.post('/api/admin/devices/:id/efrp/verify-owner', admin," in s,
    "admin_route_requires_explicit_true": "req.body?.confirmed !== true" in s,
    "admin_verification_is_persisted": "device_owner_admin_verified_at=$1" in s,
    "admin_verification_is_audited": "DEVICE_EFRP_OWNER_ADMIN_VERIFIED" in s,
    "efrp_selects_admin_verification": "device_owner_admin_verified_at" in s[s.index("app.post('/api/device/efrp/config'"):],
    "efrp_delivery_requires_admin_verification": "if (!device.device_owner_admin_verified_at)" in s,
    "app_booleans_alone_are_not_sufficient": "EFRP requiere verificación independiente de Device Owner por un administrador CREDIXCEL." in s,
    "account_ids_not_written_to_audit": "sin identificadores de cuenta" in s,
}
for name, ok in checks.items():
    print(f"EFRP_ADMIN_GATE_{name.upper()}={'PASS' if ok else 'FAIL'}")
if not all(checks.values()):
    raise SystemExit("EFRP_ADMIN_GATE_RESULT=FAIL")
print("EFRP_ADMIN_GATE_RESULT=PASS")
