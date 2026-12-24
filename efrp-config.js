/**
 * EFRP configuration route factory.
 * Dependencies are injected so the security and response contract can be tested
 * without a live database, Firebase, Render service, or real device.
 */
export function createEfrpConfigHandler({ pool, audit }) {
  return async (req, res, next) => {
    // Account identifiers are sensitive: every response, including errors, is non-cacheable.
    res.set('Cache-Control', 'no-store');
    try {
      const { deviceId, deviceToken, androidId } = req.body || {};
      if (!deviceId || !deviceToken || !androidId) {
        return res.status(400).json({ error: 'Faltan credenciales del dispositivo.' });
      }

      const found = await pool.query(
        `SELECT id, android_id, enrollment_complete, device_owner_confirmed
         FROM devices WHERE id=$1 AND device_token=$2 LIMIT 1`,
        [deviceId, deviceToken]
      );
      const device = found.rows[0];
      if (!device) return res.status(401).json({ error: 'Dispositivo no autorizado.' });
      if (!device.enrollment_complete || !device.device_owner_confirmed) {
        return res.status(409).json({ error: 'Se requiere enrolamiento completo y Device Owner confirmado.' });
      }
      if (!device.android_id || String(androidId).trim() !== String(device.android_id).trim()) {
        return res.status(403).json({ error: 'La identidad Android no coincide con el equipo enrolado.' });
      }

      const raw = String(process.env.EFRP_ALLOWED_ACCOUNT_IDS || '').trim();
      if (!raw) {
        return res.status(503).json({ configured: false, enabled: false, accounts: [],
          error: 'La lista administrativa EFRP no está configurada en el servidor.' });
      }
      const accounts = [...new Set(raw.split(',').map(value => value.trim()).filter(Boolean))];
      if (accounts.length < 1 || accounts.length > 10 ||
          accounts.some(value => !/^[0-9]{10,30}$/.test(value))) {
        console.error('EFRP configuration rejected: invalid protected account list.');
        return res.status(503).json({ configured: false, enabled: false, accounts: [],
          error: 'La configuración administrativa EFRP del servidor no es válida.' });
      }

      await audit('DEVICE_EFRP_CONFIG_DELIVERED', 'device', device.id,
        'Lista administrativa EFRP entregada a dispositivo enrolado; identificadores omitidos');
      return res.json({ configured: true, enabled: true, accounts });
    } catch (error) {
      return next(error);
    }
  };
}
