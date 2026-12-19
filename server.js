import express from 'express';
import cors from 'cors';
import pg from 'pg';
import jwt from 'jsonwebtoken';
import crypto from 'crypto';
import path from 'path';
import { fileURLToPath } from 'url';
import { cert, getApps, initializeApp } from 'firebase-admin/app';
import { getMessaging } from 'firebase-admin/messaging';

const { Pool } = pg;
const app = express();
const __dirname = path.dirname(fileURLToPath(import.meta.url));

app.use(cors());
app.use(express.json());

if (!process.env.DATABASE_URL || !process.env.ADMIN_SECRET || !process.env.ADMIN_PASSWORD) {
  throw new Error('Faltan variables de entorno obligatorias.');
}

const pool = new Pool({
  connectionString: process.env.DATABASE_URL,
  // Render Postgres uses SSL by default; isolated CI PostgreSQL can disable it explicitly.
  ssl: process.env.DATABASE_SSL === 'false' ? false : { rejectUnauthorized: false }
});

let firebaseMessaging = null;
try {
  const rawServiceAccount = process.env.FIREBASE_SERVICE_ACCOUNT_JSON;
  if (rawServiceAccount) {
    const serviceAccount = JSON.parse(rawServiceAccount);
    if (serviceAccount.project_id !== 'credixcel-control') {
      throw new Error('El proyecto Firebase no coincide con credixcel-control.');
    }
    const appFirebase = getApps()[0] || initializeApp({
      credential: cert(serviceAccount),
      projectId: serviceAccount.project_id
    });
    firebaseMessaging = getMessaging(appFirebase);
  }
} catch (error) {
  console.error('Firebase Admin no pudo inicializarse:', error.message);
}


const now = () => new Date().toISOString();
const id = () => crypto.randomUUID();

const FACTORY_RESET_AUTH_PUBLIC_KEY_DER_BASE64 = 'MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqnhb+UPJnKUk41fwAo9X0u0gf9Pw4yXvd9gT8UZyuwPXvR4T8v6kFA64QqIi6DBxiAZ0yTr8lN/03C/KvZx5rUL7h7bUDZrOqo9wEp6hPk967bXpbb+/Lbs7wWuI/Na8/wHkUCwgZ+eoXX3z5FiKZ4UPIIZWtfi0lDgfawflqXTpxMv6qAKpw5XI2Kk4BK0KWZMyeK6/Voj3SuoVXn0NR3pEhjvCsolkrB3TpP7eCMV9nR9TR1/+cajaunB+OlUsJg3aQ8glQkQ27TeKTcUfSWP04tsm/bTsUQTa+dRcMQkHUaTr4UDGQUxSCM5PNmyFTM0jMCheZDU/80moXlJrcwIDAQAB';

function factoryResetAuthKeyMatchesPublicKey() {
  const privatePem = process.env.FACTORY_RESET_AUTH_PRIVATE_KEY_PEM;
  if (!privatePem) return false;
  try {
    const actual = crypto.createPublicKey(privatePem).export({ type: 'spki', format: 'der' });
    const expected = Buffer.from(FACTORY_RESET_AUTH_PUBLIC_KEY_DER_BASE64, 'base64');
    return actual.length === expected.length && crypto.timingSafeEqual(actual, expected);
  } catch {
    return false;
  }
}

function issueFactoryResetAuthorization(deviceId, commandId, androidId) {
  const privatePem = process.env.FACTORY_RESET_AUTH_PRIVATE_KEY_PEM;
  const boundAndroidId = String(androidId || '').trim();
  if (!privatePem || !boundAndroidId) return null;
  const issuedAt = Date.now();
  const expiresAt = issuedAt + 30 * 60 * 1000;
  const payload = {
    v: 1, iss: 'CREDIXCEL-Control', aud: 'CREDIXCEL-Android',
    purpose: 'FACTORY_RESET_AUTHORIZATION', jti: id(), deviceId, commandId,
    androidId: boundAndroidId, issuedAt, expiresAt
  };
  const encoded = Buffer.from(JSON.stringify(payload)).toString('base64url');
  const signature = crypto.sign('RSA-SHA256', Buffer.from(encoded), privatePem).toString('base64url');
  return { payload, authorization: encoded + '.' + signature };
}
function normalizeImei(value) {
  return String(value || '').replace(/[\s-]/g, '');
}

function validImei(value) {
  if (!/^\d{15}$/.test(value)) return false;

  let sum = 0;

  for (let i = 0; i < 15; i++) {
    let digit = Number(value[i]);

    if (i % 2 === 1) {
      digit *= 2;
      if (digit > 9) digit -= 9;
    }

    sum += digit;
  }

  return sum % 10 === 0;
}
const DEFAULT_LOCK_MESSAGE = Object.freeze({
  screenTitle: 'CREDIXCEL CONTROL',
  title: 'CREDIXCEL CONTROL DISPOSITIVO ADMINISTRADO',
  body: 'Este equipo tiene una restricción administrativa de CREDIXCEL.',
  instructions: 'La liberación requiere una orden UNLOCK_DEVICE autenticada desde el panel.'
});

async function notifyDevicesGlobalLockMessageChanged() {
  if (!firebaseMessaging) {
    return { configured: false, targeted: 0, sent: 0, failed: 0 };
  }
  const result = await pool.query(
    "SELECT id, fcm_token FROM devices WHERE fcm_token IS NOT NULL AND fcm_token <> ''"
  );
  const outcomes = await Promise.allSettled(result.rows.map(device => firebaseMessaging.send({
    token: device.fcm_token,
    data: { action: 'UPDATE_LOCK_MESSAGE', deviceId: device.id },
    android: { priority: 'high' }
  })));
  return {
    configured: true,
    targeted: result.rows.length,
    sent: outcomes.filter(item => item.status === 'fulfilled').length,
    failed: outcomes.filter(item => item.status === 'rejected').length
  };
}

async function getGlobalLockMessage() {
  const result = await pool.query("SELECT value FROM global_settings WHERE key='lock_screen_message' LIMIT 1");
  const value = result.rows[0]?.value || DEFAULT_LOCK_MESSAGE;
  return {
    screenTitle: String(value.screenTitle || DEFAULT_LOCK_MESSAGE.screenTitle),
    title: String(value.title || DEFAULT_LOCK_MESSAGE.title),
    body: String(value.body || DEFAULT_LOCK_MESSAGE.body),
    instructions: String(value.instructions || DEFAULT_LOCK_MESSAGE.instructions)
  };
}

async function initDb() {
  await pool.query(`
    CREATE TABLE IF NOT EXISTS clients (
      id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT,
      email TEXT, created_at TEXT NOT NULL, duplicate_of TEXT
    );
    ALTER TABLE clients ADD COLUMN IF NOT EXISTS duplicate_of TEXT;
    CREATE TABLE IF NOT EXISTS contracts (
      id TEXT PRIMARY KEY, client_id TEXT NOT NULL, device_id TEXT,
      total_amount DOUBLE PRECISION DEFAULT 0,
      monthly_amount DOUBLE PRECISION DEFAULT 0,
      due_day INTEGER DEFAULT 1, status TEXT DEFAULT 'ACTIVE',
      created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS payments (
      id TEXT PRIMARY KEY, contract_id TEXT NOT NULL,
      amount DOUBLE PRECISION NOT NULL, due_date TEXT NOT NULL,
      paid_at TEXT, status TEXT DEFAULT 'PENDING'
    );
    CREATE TABLE IF NOT EXISTS devices (
      id TEXT PRIMARY KEY, enrollment_code TEXT UNIQUE NOT NULL,
      device_token TEXT UNIQUE, device_name TEXT, android_id TEXT,
      status TEXT DEFAULT 'ACTIVE', message TEXT,
      uninstall_blocked INTEGER DEFAULT 0, updated_at TEXT
    );
    CREATE TABLE IF NOT EXISTS audit (
      id TEXT PRIMARY KEY, action TEXT NOT NULL, entity TEXT,
      entity_id TEXT, details TEXT, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS global_settings (
      key TEXT PRIMARY KEY,
      value JSONB NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS client_creation_requests (
      request_key TEXT PRIMARY KEY,
      payload_hash TEXT NOT NULL,
      client_id TEXT NOT NULL,
      created_at TEXT NOT NULL
    );
  `);

  await pool.query(
    "INSERT INTO global_settings(key,value,updated_at) VALUES('lock_screen_message',$1::jsonb,$2) ON CONFLICT(key) DO NOTHING",
    [JSON.stringify(DEFAULT_LOCK_MESSAGE), now()]
  );

  await pool.query(`
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS imei_1 TEXT;
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS imei_2 TEXT;
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS imei_source TEXT DEFAULT 'manual';
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS imei_updated_at TEXT;
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS fcm_token TEXT;
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS enrollment_complete BOOLEAN NOT NULL DEFAULT FALSE;
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS device_owner_confirmed BOOLEAN NOT NULL DEFAULT FALSE;
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS enrollment_completed_at TEXT;

    CREATE TABLE IF NOT EXISTS device_commands (
      id TEXT PRIMARY KEY,
      device_id TEXT NOT NULL REFERENCES devices(id),
      action TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'PENDING',
      created_at TEXT NOT NULL,
      sent_at TEXT,
      completed_at TEXT,
      result TEXT
    );
    ALTER TABLE device_commands ADD COLUMN IF NOT EXISTS payload JSONB;
    CREATE INDEX IF NOT EXISTS device_commands_device_status_idx
      ON device_commands(device_id, status, created_at);


    CREATE UNIQUE INDEX IF NOT EXISTS devices_imei_1_unique
    ON devices(imei_1) WHERE imei_1 IS NOT NULL AND imei_1 <> '';

    CREATE UNIQUE INDEX IF NOT EXISTS devices_imei_2_unique
    ON devices(imei_2) WHERE imei_2 IS NOT NULL AND imei_2 <> '';
  `);
}
const audit = (action, entity, entityId, details = '') =>
  pool.query(
    'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
    [id(), action, entity, entityId, details, now()]
  );

function admin(req, res, next) {
  const h = req.headers.authorization || '';
  try {
    req.adminClaims = jwt.verify(h.replace('Bearer ', ''), process.env.ADMIN_SECRET);
    next();
  } catch {
    res.status(401).json({ error: 'Unauthorized' });
  }
}

app.use(express.static(path.join(__dirname, 'public')));
app.get('/health', (req, res) => res.json({ ok: true, service: 'CREDIXCEL Control' }));

app.post('/api/admin/login', (req, res) => {
  if (req.body.username !== 'admin' || req.body.password !== process.env.ADMIN_PASSWORD) {
    return res.status(401).json({ error: 'Invalid credentials' });
  }
  res.json({ token: jwt.sign({ role: 'admin' }, process.env.ADMIN_SECRET, { expiresIn: '8h' }) });
});

app.post('/api/device/enroll', async (req, res, next) => {
  try {
    const { enrollmentCode, deviceName, androidId } = req.body || {};
    const result = await pool.query('SELECT * FROM devices WHERE enrollment_code=$1', [enrollmentCode]);
    const row = result.rows[0];
    if (!row) return res.status(404).json({ error: 'Invalid enrollment code' });
    if (row.enrollment_complete) return res.status(409).json({ error: 'Este equipo ya completó su enrolamiento. La configuración está protegida y no se puede volver a enrolar.' });
    const token = crypto.randomBytes(32).toString('hex');
    await pool.query(
      'UPDATE devices SET device_token=$1,device_name=$2,android_id=$3,updated_at=$4 WHERE id=$5',
      [token, deviceName || null, androidId || null, now(), row.id]
    );
    await audit('DEVICE_ENROLLED', 'device', row.id, deviceName || '');
    const lockMessage = await getGlobalLockMessage();
    res.json({
      deviceId: row.id, deviceToken: token, status: row.status,
      message: row.message || '', lockMessage,
      lockMessageText: [lockMessage.screenTitle, lockMessage.title, lockMessage.body, lockMessage.instructions].join('\n'),
      uninstallBlocked: Boolean(row.uninstall_blocked)
    });
  } catch (e) { next(e); }
});


app.post('/api/device/fcm-token', async (req, res, next) => {
  try {
    const { deviceId, deviceToken, fcmToken } = req.body || {};
    if (!deviceId || !deviceToken || !fcmToken) {
      return res.status(400).json({ error: 'deviceId, deviceToken y fcmToken son obligatorios.' });
    }
    const result = await pool.query(
      'UPDATE devices SET fcm_token=$1, updated_at=$2 WHERE id=$3 AND device_token=$4',
      [fcmToken, now(), deviceId, deviceToken]
    );
    if (!result.rowCount) return res.status(401).json({ error: 'Dispositivo no autorizado.' });
    await audit('FCM_TOKEN_REGISTERED', 'device', deviceId);
    res.json({ registered: true });
  } catch (e) { next(e); }
});

app.post('/api/device/enrollment/complete', async (req, res, next) => {
  try {
    const { deviceId, deviceToken, deviceOwner, adminActive } = req.body || {};
    if (!deviceId || !deviceToken) return res.status(400).json({ error: 'deviceId y deviceToken son obligatorios.' });
    if (deviceOwner !== true || adminActive !== true) {
      return res.status(409).json({ error: 'El enrolamiento requiere confirmación Device Owner y administrador Android activos.' });
    }
    const completedAt = now();
    const result = await pool.query(
      `UPDATE devices
       SET enrollment_complete=TRUE, device_owner_confirmed=TRUE,
           enrollment_completed_at=COALESCE(enrollment_completed_at,$1), updated_at=$1
       WHERE id=$2 AND device_token=$3 AND fcm_token IS NOT NULL AND fcm_token <> ''
       RETURNING id, enrollment_complete, enrollment_completed_at`,
      [completedAt, deviceId, deviceToken]
    );
    if (!result.rowCount) return res.status(401).json({ error: 'Dispositivo no autorizado o token inválido, o FCM aún no registrado.' });
    await audit('DEVICE_ENROLLMENT_COMPLETED', 'device', deviceId, result.rows[0].enrollment_completed_at);
    res.json({ completed: true, enrollmentComplete: true, completedAt: result.rows[0].enrollment_completed_at });
  } catch (e) { next(e); }
});

app.post('/api/device/commands/claim', async (req, res, next) => {
  try {
    const { deviceId, deviceToken, commandId } = req.body || {};
    const device = await pool.query(
      'SELECT id FROM devices WHERE id=$1 AND device_token=$2',
      [deviceId, deviceToken]
    );
    if (!device.rowCount) return res.status(401).json({ error: 'Dispositivo no autorizado.' });
    const result = await pool.query(
      `UPDATE device_commands SET status='PROCESSING'
       WHERE id=$1 AND device_id=$2 AND status='SENT'
       RETURNING id, action, payload`,
      [commandId, deviceId]
    );
    if (!result.rowCount) return res.status(404).json({ error: 'Orden no disponible.' });
    res.json({
      commandId: result.rows[0].id,
      action: result.rows[0].action,
      authorization: result.rows[0].payload?.authorization || null
    });
  } catch (e) { next(e); }
});

app.post('/api/device/commands/ack', async (req, res, next) => {
  try {
    const { deviceId, deviceToken, commandId, success, result = '' } = req.body || {};
    const device = await pool.query(
      'SELECT id FROM devices WHERE id=$1 AND device_token=$2',
      [deviceId, deviceToken]
    );
    if (!device.rowCount) return res.status(401).json({ error: 'Dispositivo no autorizado.' });

    const command = await pool.query(
      'SELECT action, status, result FROM device_commands WHERE id=$1 AND device_id=$2',
      [commandId, deviceId]
    );
    if (!command.rowCount) return res.status(404).json({ error: 'Orden no encontrada.' });

    const ok = success === true;
    const finalStatus = ok ? 'EXECUTED' : 'FAILED';
    const safeResult = String(result).slice(0, 500);

    // An ACK whose response was lost may be safely retried by the device.
    if (command.rows[0].status !== 'PROCESSING') {
      if (command.rows[0].status === finalStatus && command.rows[0].result === safeResult) {
        return res.json({ acknowledged: true, status: finalStatus, idempotent: true });
      }
      return res.status(409).json({ error: 'La orden ya fue finalizada con otro resultado.' });
    }

    await pool.query(
      'UPDATE device_commands SET status=$1, completed_at=$2, result=$3 WHERE id=$4',
      [finalStatus, now(), safeResult, commandId]
    );

    if (ok && command.rows[0].action === 'UNLOCK_DEVICE') {
      // Revalidate the contract at execution time, not only when the admin queued the command.
      const activeContract = await pool.query(
        "SELECT id FROM contracts WHERE device_id=$1 AND status='ACTIVE' ORDER BY created_at DESC, id DESC LIMIT 1",
        [deviceId]
      );
      const currentDevice = await pool.query(
        'SELECT status FROM devices WHERE id=$1',
        [deviceId]
      );
      if (!activeContract.rowCount || !currentDevice.rowCount || currentDevice.rows[0].status !== 'LOCKED') {
        const reason = !activeContract.rowCount
          ? 'Contrato ya no está ACTIVE; liberación rechazada.'
          : 'El dispositivo ya no está confirmado como LOCKED; liberación rechazada.';
        await pool.query(
          "UPDATE device_commands SET status='FAILED', completed_at=$1, result=$2 WHERE id=$3",
          [now(), reason, commandId]
        );
        await audit('DEVICE_UNLOCK_REJECTED', 'device', deviceId, reason);
        return res.status(409).json({ error: reason });
      }
    }

    if (ok && command.rows[0].action === 'LOCK_DEVICE') {
      await pool.query(
        "UPDATE devices SET status='LOCKED', message='Pantalla administrativa CREDIXCEL confirmada por el dispositivo', updated_at=$1 WHERE id=$2",
        [now(), deviceId]
      );
      await audit('DEVICE_LOCKED_REMOTE', 'device', deviceId, commandId);
    } else if (ok && command.rows[0].action === 'UNLOCK_DEVICE') {
      await pool.query(
        "UPDATE devices SET status='ACTIVE', message='Liberación administrativa CREDIXCEL confirmada por el dispositivo', updated_at=$1 WHERE id=$2",
        [now(), deviceId]
      );
      await audit('DEVICE_UNLOCKED_REMOTE', 'device', deviceId, commandId);
    } else if (ok && command.rows[0].action === 'PING') {
      // PING only proves FCM delivery + authenticated claim/ACK. It never changes device state.
      await audit('DEVICE_PING_ACKNOWLEDGED', 'device', deviceId, commandId);
    } else if (ok && command.rows[0].action === 'AUTHORIZE_FACTORY_RESET') {
      await audit('FACTORY_RESET_AUTHORIZATION_EXECUTED', 'device', deviceId,
        'commandId=' + commandId + '; result=' + safeResult);
    } else if (!ok) {
      await audit('DEVICE_COMMAND_FAILED', 'device', deviceId, safeResult);
    }
    res.json({ acknowledged: true, status: finalStatus });
  } catch (e) { next(e); }
});

app.post('/api/device/sync', async (req, res, next) => {
  try {
    const { deviceId, deviceToken } = req.body || {};
    const result = await pool.query(
      `SELECT d.*, c.status AS contract_status
       FROM devices d
       LEFT JOIN LATERAL (
         SELECT status FROM contracts
         WHERE device_id=d.id
         ORDER BY created_at DESC, id DESC LIMIT 1
       ) c ON TRUE
       WHERE d.id=$1 AND d.device_token=$2`,
      [deviceId, deviceToken]
    );
    const row = result.rows[0];
    if (!row) return res.status(401).json({ error: 'Unauthorized device' });
    await pool.query('UPDATE devices SET updated_at=$1 WHERE id=$2', [now(), deviceId]);
    const lockMessage = await getGlobalLockMessage();
    res.json({
      deviceId: row.id, status: row.status, message: row.message || '',
      lockMessage,
      lockMessageText: [lockMessage.screenTitle, lockMessage.title, lockMessage.body, lockMessage.instructions].join('\n'),
      uninstallBlocked: Boolean(row.uninstall_blocked),
      contractStatus: row.contract_status || 'NONE', enrollmentComplete: Boolean(row.enrollment_complete), updatedAt: row.updated_at
    });
  } catch (e) { next(e); }
});

app.get('/api/admin/lock-message', admin, async (req, res, next) => {
  try { res.json(await getGlobalLockMessage()); }
  catch (e) { next(e); }
});

app.put('/api/admin/lock-message', admin, async (req, res, next) => {
  try {
    const input = req.body || {};
    const value = {
      screenTitle: String(input.screenTitle || '').trim(),
      title: String(input.title || '').trim(),
      body: String(input.body || '').trim(),
      instructions: String(input.instructions || '').trim()
    };
    const limits = { screenTitle: 80, title: 120, body: 1000, instructions: 1000 };
    for (const [field, limit] of Object.entries(limits)) {
      if (!value[field]) return res.status(400).json({ error: 'El campo ' + field + ' no puede estar vacío.' });
      if (value[field].length > limit) return res.status(400).json({ error: 'El campo ' + field + ' supera el límite de ' + limit + ' caracteres.' });
    }
    await pool.query(
      `INSERT INTO global_settings(key,value,updated_at)
       VALUES('lock_screen_message',$1::jsonb,$2)
       ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at`,
      [JSON.stringify(value), now()]
    );
    await audit('GLOBAL_LOCK_MESSAGE_UPDATED', 'settings', 'lock_screen_message');
    const notifications = await notifyDevicesGlobalLockMessageChanged();
    res.json({ saved: true, message: value, notifications });
  } catch (e) { next(e); }
});

app.post('/api/admin/lock-message/reset', admin, async (req, res, next) => {
  try {
    await pool.query(
      `INSERT INTO global_settings(key,value,updated_at)
       VALUES('lock_screen_message',$1::jsonb,$2)
       ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at`,
      [JSON.stringify(DEFAULT_LOCK_MESSAGE), now()]
    );
    await audit('GLOBAL_LOCK_MESSAGE_RESET', 'settings', 'lock_screen_message');
    const notifications = await notifyDevicesGlobalLockMessageChanged();
    res.json({ saved: true, message: DEFAULT_LOCK_MESSAGE, notifications });
  } catch (e) { next(e); }
});

app.get('/api/admin/dashboard', admin, async (req, res, next) => {
  try {
    const q = await pool.query(`
      SELECT
        (SELECT COUNT(*) FROM clients WHERE duplicate_of IS NULL) AS clients,
        (SELECT COUNT(*) FROM devices) AS devices,
        (SELECT COUNT(*) FROM devices WHERE status='ACTIVE') AS active,
        (SELECT COUNT(*) FROM devices WHERE status='PAYMENT_DUE') AS due,
        (SELECT COUNT(*) FROM devices WHERE status='LOCKED') AS locked,
        (SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='PENDING') AS pending
    `);
    const r = q.rows[0];
    res.json(Object.fromEntries(Object.entries(r).map(([k,v]) => [k, Number(v)])));
  } catch (e) { next(e); }
});

app.get('/api/admin/devices', admin, async (req, res, next) => {
  try {
    const r = await pool.query(`
      SELECT d.*, (d.fcm_token IS NOT NULL AND d.fcm_token <> '') AS fcm_registered,
      enrollment.enrolled_at,
      c.name AS client_name, c.phone AS client_phone, c.id AS client_id,
      ct.id AS contract_id, ct.status AS contract_status,
      (
        d.status='LOCKED' AND (
          SELECT cmd.action
          FROM device_commands cmd
          WHERE cmd.device_id=d.id
            AND cmd.action IN ('LOCK_DEVICE','UNLOCK_DEVICE')
            AND cmd.status='EXECUTED'
          ORDER BY cmd.created_at DESC, cmd.id DESC
          LIMIT 1
        )='LOCK_DEVICE'
      ) AS unlock_ready,
      pending.id AS pending_command_id,
      pending.action AS pending_command_action,
      pending.status AS pending_command_status,
      reset_auth.status AS factory_reset_auth_status,
      reset_auth.payload->>'expiresAt' AS factory_reset_authorization_expires_at
      FROM devices d
      LEFT JOIN LATERAL (
        SELECT id, action, status
        FROM device_commands
        WHERE device_id=d.id
          AND action IN ('LOCK_DEVICE','UNLOCK_DEVICE')
          AND status IN ('SENT','PROCESSING')
        ORDER BY created_at DESC, id DESC
        LIMIT 1
      ) pending ON TRUE
      LEFT JOIN LATERAL (
        SELECT id, client_id, status
        FROM contracts
        WHERE device_id=d.id
        ORDER BY created_at DESC, id DESC
        LIMIT 1
      ) ct ON TRUE
      LEFT JOIN LATERAL (
        SELECT MAX(created_at) AS enrolled_at
        FROM audit
        WHERE entity='device' AND entity_id=d.id AND action='DEVICE_ENROLLED'
      ) enrollment ON TRUE
      LEFT JOIN LATERAL (
        SELECT status, payload
        FROM device_commands
        WHERE device_id=d.id AND action='AUTHORIZE_FACTORY_RESET'
        ORDER BY created_at DESC, id DESC LIMIT 1
      ) reset_auth ON TRUE
      LEFT JOIN clients c ON c.id=ct.client_id
      ORDER BY enrollment.enrolled_at DESC NULLS LAST, d.updated_at DESC
    `);
    res.json(r.rows.map(device => ({
      ...device,
      factory_reset_auth_configured: Boolean(process.env.FACTORY_RESET_AUTH_PRIVATE_KEY_PEM),
      factory_reset_auth_key_matches: factoryResetAuthKeyMatchesPublicKey()
    })));
  } catch (e) { next(e); }
});

app.post('/api/admin/devices', admin, async (req, res, next) => {
  try {
    const deviceId = id(), code = crypto.randomBytes(5).toString('hex').toUpperCase();
    await pool.query('INSERT INTO devices(id,enrollment_code,updated_at) VALUES($1,$2,$3)', [deviceId, code, now()]);
    await audit('DEVICE_CREATED', 'device', deviceId, code);
    res.json({ id: deviceId, enrollmentCode: code });
  } catch (e) { next(e); }
});
app.put('/api/admin/devices/:id/imei', admin, async (req, res, next) => {
  try {
    const imei1 = normalizeImei(req.body.imei1);
    const imei2 = normalizeImei(req.body.imei2);

    if ((imei1 && !validImei(imei1)) || (imei2 && !validImei(imei2))) {
      return res.status(400).json({ error: 'Cada IMEI debe tener 15 dígitos válidos.' });
    }

    if (imei1 && imei2 && imei1 === imei2) {
      return res.status(400).json({ error: 'IMEI 1 e IMEI 2 deben ser diferentes.' });
    }

    const exists = await pool.query(
      `SELECT id FROM devices
       WHERE id <> $1 AND (
         ($2 <> '' AND (imei_1 = $2 OR imei_2 = $2))
         OR ($3 <> '' AND (imei_1 = $3 OR imei_2 = $3))
       ) LIMIT 1`,
      [req.params.id, imei1, imei2]
    );

    if (exists.rowCount) {
      return res.status(409).json({ error: 'Ese IMEI ya está registrado en otro equipo.' });
    }

    const result = await pool.query(
      `UPDATE devices
       SET imei_1 = $1, imei_2 = $2,
           imei_source = 'manual',
           imei_updated_at = $3,
           updated_at = $3
       WHERE id = $4`,
      [imei1 || null, imei2 || null, now(), req.params.id]
    );

    if (!result.rowCount) {
      return res.status(404).json({ error: 'Equipo no encontrado.' });
    }

    await audit('DEVICE_IMEI_UPDATED', 'device', req.params.id, 'IMEI actualizado');
    res.json({ updated: result.rowCount });
  } catch (e) {
    if (e.code === '23505') {
      return res.status(409).json({ error: 'Ese IMEI ya está registrado.' });
    }
    next(e);
  }
});

app.post('/api/admin/devices/:id/lock', admin, async (req, res, next) => {
  try {
    const found = await pool.query(
      'SELECT id, status, fcm_token FROM devices WHERE id=$1',
      [req.params.id]
    );
    const device = found.rows[0];
    if (!device) return res.status(404).json({ error: 'Equipo no encontrado.' });
    if (!['ACTIVE', 'PAYMENT_DUE'].includes(device.status)) {
      return res.status(409).json({ error: 'El equipo no está en un estado que permita esta orden.' });
    }
    const pendingCommand = await pool.query(
      `SELECT id FROM device_commands
       WHERE device_id=$1
         AND action IN ('LOCK_DEVICE','UNLOCK_DEVICE')
         AND status IN ('SENT','PROCESSING')
       LIMIT 1`,
      [device.id]
    );
    if (pendingCommand.rowCount) {
      return res.status(409).json({ error: 'Ya existe una orden de bloqueo o liberación pendiente. Espera la confirmación del equipo antes de enviar otra.' });
    }
    if (!device.fcm_token) {
      return res.status(409).json({ error: 'El equipo todavía no ha registrado su token FCM. Abre la aplicación y sincroniza.' });
    }
    if (!firebaseMessaging) {
      return res.status(503).json({ error: 'Firebase Cloud Messaging no está configurado en el servidor.' });
    }

    const commandId = id();
    await pool.query(
      "INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at) VALUES($1,$2,'LOCK_DEVICE','SENT',$3,$3)",
      [commandId, device.id, now()]
    );
    try {
      await firebaseMessaging.send({
        token: device.fcm_token,
        data: { commandId, deviceId: device.id, action: 'LOCK_DEVICE' },
        android: { priority: 'high' }
      });
      await audit('DEVICE_LOCK_COMMAND_SENT', 'device', device.id, commandId);
      res.json({ queued: true, commandId, message: 'Orden enviada; el estado cambiará cuando el equipo confirme la ejecución.' });
    } catch (sendError) {
      await pool.query(
        "UPDATE device_commands SET status='FAILED', completed_at=$1, result=$2 WHERE id=$3",
        [now(), String(sendError.message).slice(0, 500), commandId]
      );
      await audit('DEVICE_LOCK_COMMAND_SEND_FAILED', 'device', device.id, String(sendError.message).slice(0, 300));
      res.status(502).json({ error: 'No se pudo enviar la notificación al dispositivo.' });
    }
  } catch (e) { next(e); }
});

app.post('/api/admin/devices/:id/unlock', admin, async (req, res, next) => {
  try {
    const found = await pool.query(
      'SELECT id, status, fcm_token FROM devices WHERE id=$1',
      [req.params.id]
    );
    const device = found.rows[0];
    if (!device) return res.status(404).json({ error: 'Equipo no encontrado.' });
    if (device.status !== 'LOCKED') {
      return res.status(409).json({ error: 'Solo se puede liberar un equipo cuyo estado confirmado sea LOCKED.' });
    }
    if (!device.fcm_token) {
      return res.status(409).json({ error: 'El equipo todavía no ha registrado su token FCM.' });
    }

    const contract = await pool.query(
      "SELECT id FROM contracts WHERE device_id=$1 AND status='ACTIVE' ORDER BY created_at DESC, id DESC LIMIT 1",
      [device.id]
    );
    if (!contract.rowCount) {
      return res.status(409).json({ error: 'La liberación requiere un contrato ACTIVE asociado a este equipo.' });
    }

    const lastConfirmedAction = await pool.query(
      `SELECT action
       FROM device_commands
       WHERE device_id=$1
         AND action IN ('LOCK_DEVICE','UNLOCK_DEVICE')
         AND status='EXECUTED'
       ORDER BY created_at DESC, id DESC
       LIMIT 1`,
      [device.id]
    );
    if (!lastConfirmedAction.rowCount || lastConfirmedAction.rows[0].action !== 'LOCK_DEVICE') {
      return res.status(409).json({ error: 'No existe un bloqueo remoto confirmado vigente para este equipo.' });
    }

    const pendingCommand = await pool.query(
      `SELECT id FROM device_commands
       WHERE device_id=$1
         AND action IN ('LOCK_DEVICE','UNLOCK_DEVICE')
         AND status IN ('SENT','PROCESSING')
       LIMIT 1`,
      [device.id]
    );
    if (pendingCommand.rowCount) {
      return res.status(409).json({ error: 'Ya existe una orden de bloqueo o liberación pendiente para este equipo.' });
    }
    if (!firebaseMessaging) {
      return res.status(503).json({ error: 'Firebase Cloud Messaging no está configurado en el servidor.' });
    }

    const commandId = id();
    await pool.query(
      "INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at) VALUES($1,$2,'UNLOCK_DEVICE','SENT',$3,$3)",
      [commandId, device.id, now()]
    );
    try {
      await firebaseMessaging.send({
        token: device.fcm_token,
        data: { commandId, deviceId: device.id, action: 'UNLOCK_DEVICE' },
        android: { priority: 'high' }
      });
      await audit('DEVICE_UNLOCK_COMMAND_SENT', 'device', device.id, commandId);
      res.json({ queued: true, commandId, message: 'Orden de liberación enviada; el estado será ACTIVE solo después del ACK autenticado del dispositivo.' });
    } catch (sendError) {
      await pool.query(
        "UPDATE device_commands SET status='FAILED', completed_at=$1, result=$2 WHERE id=$3",
        [now(), String(sendError.message).slice(0, 500), commandId]
      );
      await audit('DEVICE_UNLOCK_COMMAND_SEND_FAILED', 'device', device.id, String(sendError.message).slice(0, 300));
      res.status(502).json({ error: 'No se pudo enviar la orden de liberación por FCM.' });
    }
  } catch (e) { next(e); }
});


app.post('/api/admin/devices/:id/authorize-factory-reset', admin, async (req, res, next) => {
  try {
    const found = await pool.query(
      'SELECT id, android_id, fcm_token, enrollment_complete, device_owner_confirmed FROM devices WHERE id=$1',
      [req.params.id]
    );
    const device = found.rows[0];
    if (!device) return res.status(404).json({ error: 'Equipo no encontrado.' });
    if (!device.enrollment_complete || !device.device_owner_confirmed) {
      return res.status(409).json({ error: 'Se requiere enrolamiento completo y Device Owner confirmado.' });
    }
    if (!device.fcm_token) return res.status(409).json({ error: 'El equipo no tiene token FCM registrado.' });
    if (!device.android_id) return res.status(409).json({ error: 'Falta Android ID; no se puede vincular la autorización al equipo.' });
    if (!firebaseMessaging) return res.status(503).json({ error: 'Firebase Cloud Messaging no está configurado.' });
    if (!factoryResetAuthKeyMatchesPublicKey()) {
      return res.status(503).json({ error: 'La clave privada RSA de restablecimiento no coincide con la clave pública integrada en Android o no está configurada.' });
    }
    const pending = await pool.query(
      "SELECT id FROM device_commands WHERE device_id=$1 AND status IN ('SENT','PROCESSING') LIMIT 1",
      [device.id]
    );
    if (pending.rowCount) {
      return res.status(409).json({ error: 'Hay otra orden pendiente. Espera su confirmación antes de autorizar el restablecimiento.' });
    }
    const commandId = id();
    const signed = issueFactoryResetAuthorization(device.id, commandId, device.android_id);
    if (!signed) return res.status(503).json({ error: 'No se pudo emitir la autorización firmada.' });
    const payload = { authorization: signed.authorization, expiresAt: signed.payload.expiresAt };
    await pool.query(
      "INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at,payload) VALUES($1,$2,'AUTHORIZE_FACTORY_RESET','SENT',$3,$3,$4::jsonb)",
      [commandId, device.id, now(), JSON.stringify(payload)]
    );
    try {
      await firebaseMessaging.send({
        token: device.fcm_token,
        data: { commandId, deviceId: device.id, action: 'AUTHORIZE_FACTORY_RESET' },
        android: { priority: 'high' }
      });
      const actor = req.adminClaims?.sub || req.adminClaims?.role || 'admin';
      await audit('FACTORY_RESET_AUTHORIZATION_SENT', 'device', device.id,
        'admin=' + actor + '; commandId=' + commandId + '; expiresAt=' + new Date(signed.payload.expiresAt).toISOString());
      res.json({
        queued: true, commandId, expiresAt: new Date(signed.payload.expiresAt).toISOString(),
        message: 'Autorización firmada enviada. Android permitirá el restablecimiento durante un máximo de 30 minutos; no ejecuta el restablecimiento.'
      });
    } catch (sendError) {
      await pool.query(
        "UPDATE device_commands SET status='FAILED', completed_at=$1, result=$2 WHERE id=$3",
        [now(), String(sendError.message).slice(0, 500), commandId]
      );
      await audit('FACTORY_RESET_AUTHORIZATION_SEND_FAILED', 'device', device.id, String(sendError.message).slice(0, 300));
      res.status(502).json({ error: 'No se pudo enviar la autorización al dispositivo.' });
    }
  } catch (e) { next(e); }
});

app.post('/api/admin/devices/:id/ping', admin, async (req, res, next) => {
  try {
    if (!firebaseMessaging) {
      return res.status(503).json({ error: 'Firebase Cloud Messaging no está configurado en el servidor.' });
    }
    const found = await pool.query(
      'SELECT id, status, fcm_token FROM devices WHERE id=$1',
      [req.params.id]
    );
    const device = found.rows[0];
    if (!device) return res.status(404).json({ error: 'Equipo no encontrado.' });
    if (device.status !== 'ACTIVE') {
      return res.status(409).json({ error: 'PING solo está permitido para equipos en estado ACTIVE.' });
    }
    if (!device.fcm_token) {
      return res.status(409).json({ error: 'El equipo todavía no ha registrado su token FCM. Abre la aplicación y sincroniza.' });
    }

    const commandId = id();
    await pool.query(
      "INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at) VALUES($1,$2,'PING','SENT',$3,$3)",
      [commandId, device.id, now()]
    );
    try {
      await firebaseMessaging.send({
        token: device.fcm_token,
        data: { commandId, deviceId: device.id, action: 'PING' },
        android: { priority: 'high' }
      });
      await audit('DEVICE_PING_SENT', 'device', device.id, commandId);
      res.json({ queued: true, commandId, action: 'PING', message: 'PING enviado; no modifica el estado ni bloquea el equipo.' });
    } catch (sendError) {
      await pool.query(
        "UPDATE device_commands SET status='FAILED', completed_at=$1, result=$2 WHERE id=$3",
        [now(), String(sendError.message).slice(0, 500), commandId]
      );
      await audit('DEVICE_PING_SEND_FAILED', 'device', device.id, String(sendError.message).slice(0, 300));
      res.status(502).json({ error: 'No se pudo enviar la prueba PING por FCM.' });
    }
  } catch (e) { next(e); }
});

app.post('/api/admin/devices/:id/state', admin, async (req, res, next) => {
  try {
    const { status, message = '' } = req.body;
    if (!['ACTIVE', 'LOCKED', 'PAYMENT_DUE'].includes(status)) return res.status(400).json({ error: 'Invalid state' });
    const r = await pool.query('UPDATE devices SET status=$1,message=$2,updated_at=$3 WHERE id=$4', [status, message, now(), req.params.id]);
    await audit('DEVICE_STATE_CHANGED', 'device', req.params.id, `${status}: ${message}`);
    res.json({ updated: r.rowCount });
  } catch (e) { next(e); }
});

app.post('/api/admin/devices/:id/uninstall-policy', admin, async (req, res, next) => {
  try {
    const blocked = Boolean(req.body.blocked);
    const r = await pool.query('UPDATE devices SET uninstall_blocked=$1,updated_at=$2 WHERE id=$3', [blocked ? 1 : 0, now(), req.params.id]);
    await audit(blocked ? 'UNINSTALL_BLOCKED' : 'UNINSTALL_ALLOWED', 'device', req.params.id);
    res.json({ updated: r.rowCount, blocked });
  } catch (e) { next(e); }
});

app.get('/api/admin/clients', admin, async (req, res, next) => {
  try {
    const result = await pool.query(`
      SELECT c.*, target.name AS duplicate_of_name
      FROM clients c
      LEFT JOIN clients target ON target.id = c.duplicate_of
      ORDER BY c.created_at DESC
    `);
    res.json(result.rows);
  } catch (e) { next(e); }
});

app.post('/api/admin/clients', admin, async (req, res, next) => {
  const requestKey = String(req.get('Idempotency-Key') || '').trim();
  const name = String(req.body?.name || '').trim();
  const phone = String(req.body?.phone || '').trim();
  const email = String(req.body?.email || '').trim();

  if (!name) return res.status(400).json({ error: 'Escribe el nombre del cliente.' });
  if (!/^[a-zA-Z0-9-]{16,100}$/.test(requestKey)) {
    return res.status(400).json({ error: 'Falta una clave válida para evitar registros duplicados. Actualiza el panel e inténtalo de nuevo.' });
  }

  const payloadHash = crypto.createHash('sha256')
    .update(JSON.stringify({ name, phone, email }))
    .digest('hex');
  const db = await pool.connect();

  try {
    await db.query('BEGIN');
    // Serialize concurrent retries that carry the same idempotency key.
    await db.query('SELECT pg_advisory_xact_lock(hashtext($1))', [requestKey]);

    const previous = await db.query(
      'SELECT payload_hash, client_id FROM client_creation_requests WHERE request_key=$1',
      [requestKey]
    );

    if (previous.rowCount) {
      if (previous.rows[0].payload_hash !== payloadHash) {
        await db.query('ROLLBACK');
        return res.status(409).json({ error: 'Esta solicitud ya se usó con otros datos. Inicia un nuevo registro.' });
      }
      await db.query('COMMIT');
      return res.json({ id: previous.rows[0].client_id, duplicate: true });
    }

    const clientId = id();
    const createdAt = now();
    await db.query(
      'INSERT INTO clients(id,name,phone,email,created_at) VALUES($1,$2,$3,$4,$5)',
      [clientId, name, phone, email, createdAt]
    );
    await db.query(
      'INSERT INTO client_creation_requests(request_key,payload_hash,client_id,created_at) VALUES($1,$2,$3,$4)',
      [requestKey, payloadHash, clientId, createdAt]
    );
    await db.query(
      'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
      [id(), 'CLIENT_CREATED', 'client', clientId, name, createdAt]
    );
    await db.query('COMMIT');
    res.json({ id: clientId, duplicate: false });
  } catch (e) {
    await db.query('ROLLBACK').catch(() => {});
    next(e);
  } finally {
    db.release();
  }
});

app.put('/api/admin/clients/:id', admin, async (req, res, next) => {
  const clientId = String(req.params.id || '').trim();
  const name = String(req.body?.name || '').trim();
  const phone = String(req.body?.phone || '').trim();
  const email = String(req.body?.email || '').trim();
  if (!name) return res.status(400).json({ error: 'El nombre del cliente es obligatorio.' });

  const db = await pool.connect();
  try {
    await db.query('BEGIN');
    const existing = await db.query(
      'SELECT id, duplicate_of FROM clients WHERE id=$1 FOR UPDATE',
      [clientId]
    );
    if (!existing.rowCount) {
      await db.query('ROLLBACK');
      return res.status(404).json({ error: 'Cliente no encontrado.' });
    }
    if (existing.rows[0].duplicate_of) {
      await db.query('ROLLBACK');
      return res.status(409).json({ error: 'Este registro está marcado como duplicado. Edita el cliente principal.' });
    }
    await db.query(
      'UPDATE clients SET name=$1, phone=$2, email=$3 WHERE id=$4',
      [name, phone, email, clientId]
    );
    await db.query(
      'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
      [id(), 'CLIENT_UPDATED', 'client', clientId, name, now()]
    );
    await db.query('COMMIT');
    res.json({ updated: true, id: clientId });
  } catch (e) {
    await db.query('ROLLBACK').catch(() => {});
    next(e);
  } finally {
    db.release();
  }
});

app.post('/api/admin/clients/:id/mark-duplicate', admin, async (req, res, next) => {
  const duplicateId = String(req.params.id || '').trim();
  const primaryId = String(req.body?.primaryClientId || '').trim();
  if (!primaryId || duplicateId === primaryId) {
    return res.status(400).json({ error: 'Selecciona otro cliente como registro principal.' });
  }

  const db = await pool.connect();
  try {
    await db.query('BEGIN');
    const rows = await db.query(
      'SELECT id, duplicate_of FROM clients WHERE id = ANY($1::text[]) FOR UPDATE',
      [[duplicateId, primaryId]]
    );
    const duplicate = rows.rows.find(row => row.id === duplicateId);
    const primary = rows.rows.find(row => row.id === primaryId);
    if (!duplicate || !primary) {
      await db.query('ROLLBACK');
      return res.status(404).json({ error: 'No se encontró uno de los clientes seleccionados.' });
    }
    if (duplicate.duplicate_of) {
      await db.query('ROLLBACK');
      return res.status(409).json({ error: 'Este cliente ya está marcado como duplicado.' });
    }
    if (primary.duplicate_of) {
      await db.query('ROLLBACK');
      return res.status(409).json({ error: 'El cliente principal seleccionado también está marcado como duplicado.' });
    }

    const [contracts, requests] = await Promise.all([
      db.query('SELECT id FROM contracts WHERE client_id=$1 LIMIT 1', [duplicateId]),
      db.query('SELECT request_key FROM client_creation_requests WHERE client_id=$1 LIMIT 1', [duplicateId])
    ]);
    if (contracts.rowCount || requests.rowCount) {
      await db.query('ROLLBACK');
      return res.status(409).json({
        error: 'No se puede marcar: el cliente tiene contratos o solicitudes de registro asociados.'
      });
    }

    await db.query(
      'UPDATE clients SET duplicate_of=$1 WHERE id=$2',
      [primaryId, duplicateId]
    );
    await db.query(
      'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
      [id(), 'CLIENT_MARKED_DUPLICATE', 'client', duplicateId, 'Duplicado de cliente ' + primaryId, now()]
    );
    await db.query('COMMIT');
    res.json({ marked: true, duplicateId, primaryClientId: primaryId });
  } catch (e) {
    await db.query('ROLLBACK').catch(() => {});
    next(e);
  } finally {
    db.release();
  }
});

app.get('/api/admin/contracts', admin, async (req, res, next) => {
  try {
    res.json((await pool.query(`
      SELECT ct.*, c.name AS client_name, d.device_name, d.enrollment_code
      FROM contracts ct JOIN clients c ON c.id=ct.client_id
      LEFT JOIN devices d ON d.id=ct.device_id ORDER BY ct.created_at DESC
    `)).rows);
  } catch (e) { next(e); }
});

app.post('/api/admin/contracts', admin, async (req, res, next) => {
  try {
    const { clientId, deviceId = null, totalAmount = 0, monthlyAmount = 0, dueDay = 1 } = req.body;
    if (!clientId) return res.status(400).json({ error: 'clientId required' });
    if (!Number.isFinite(Number(totalAmount)) || Number(totalAmount) < 0 ||
        !Number.isFinite(Number(monthlyAmount)) || Number(monthlyAmount) < 0 ||
        !Number.isInteger(Number(dueDay)) || Number(dueDay) < 1 || Number(dueDay) > 31) {
      return res.status(400).json({ error: 'Montos o día de pago inválidos.' });
    }
    const clientExists = await pool.query('SELECT id, duplicate_of FROM clients WHERE id=$1', [clientId]);
    if (!clientExists.rowCount) return res.status(404).json({ error: 'Cliente no encontrado.' });
    if (clientExists.rows[0].duplicate_of) {
      return res.status(409).json({ error: 'No se pueden crear contratos para un registro marcado como duplicado.' });
    }
    if (deviceId) {
      const deviceExists = await pool.query(
        'SELECT id FROM devices WHERE id=$1 AND device_token IS NOT NULL',
        [deviceId]
      );
      if (!deviceExists.rowCount) return res.status(404).json({ error: 'Equipo no encontrado o todavía no está enrolado.' });
      const activeContract = await pool.query(
        "SELECT id FROM contracts WHERE device_id=$1 AND status='ACTIVE' LIMIT 1",
        [deviceId]
      );
      if (activeContract.rowCount) {
        return res.status(409).json({ error: 'El equipo ya tiene un contrato ACTIVE asociado.' });
      }
    }
    const contractId = id();
    await pool.query(
      'INSERT INTO contracts(id,client_id,device_id,total_amount,monthly_amount,due_day,status,created_at) VALUES($1,$2,$3,$4,$5,$6,$7,$8)',
      [contractId, clientId, deviceId, totalAmount, monthlyAmount, dueDay, 'ACTIVE', now()]
    );
    await audit('CONTRACT_CREATED', 'contract', contractId);
    res.json({ id: contractId });
  } catch (e) { next(e); }
});

app.get('/api/admin/payments', admin, async (req, res, next) => {
  try {
    res.json((await pool.query(`
      SELECT p.*, ct.client_id, c.name AS client_name FROM payments p
      JOIN contracts ct ON ct.id=p.contract_id JOIN clients c ON c.id=ct.client_id
      ORDER BY p.due_date DESC
    `)).rows);
  } catch (e) { next(e); }
});

app.post('/api/admin/payments', admin, async (req, res, next) => {
  try {
    const { contractId, amount, dueDate } = req.body;
    if (!contractId || !amount || !dueDate) return res.status(400).json({ error: 'contractId, amount and dueDate required' });
    const paymentId = id();
    await pool.query('INSERT INTO payments(id,contract_id,amount,due_date,status) VALUES($1,$2,$3,$4,$5)', [paymentId, contractId, amount, dueDate, 'PENDING']);
    await audit('PAYMENT_CREATED', 'payment', paymentId);
    res.json({ id: paymentId });
  } catch (e) { next(e); }
});

app.post('/api/admin/payments/:id/pay', admin, async (req, res, next) => {
  try {
    const r = await pool.query("UPDATE payments SET status='PAID',paid_at=$1 WHERE id=$2", [now(), req.params.id]);
    await audit('PAYMENT_PAID', 'payment', req.params.id);
    res.json({ updated: r.rowCount });
  } catch (e) { next(e); }
});

app.get('/api/admin/audit', admin, async (req, res, next) => {
  try { res.json((await pool.query('SELECT * FROM audit ORDER BY created_at DESC LIMIT 200')).rows); }
  catch (e) { next(e); }
});

app.use((err, req, res, next) => {
  console.error('Request failed:', err.message);
  res.status(500).json({ error: 'Internal server error' });
});

const port = process.env.PORT || 3000;
initDb()
  .then(() => app.listen(port, () => console.log(`CREDIXCEL Control API running on :${port}`)))
  .catch(err => {
    console.error('Database initialization failed:', err.message);
    process.exit(1);
  });

