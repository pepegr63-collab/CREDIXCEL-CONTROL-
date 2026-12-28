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
const hashRecoveryCode = value => crypto.createHash('sha256').update(String(value)).digest('hex');
const hashConfigPassword = (password, salt) => crypto.scryptSync(String(password), salt, 64).toString('hex');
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

// Offline manual-unlock authorizations are signed by a server-only RSA private key.
// The corresponding public key is embedded in Android; never store the private key in the APK.
const OFFLINE_UNLOCK_EMBEDDED_PUBLIC_KEY_SHA256 = '697dac677d1da877968b0fd21286c2a7586ff8d0e68df41071a172d271f2d024';

function offlineUnlockKeyMatchesEmbedded() {
  const privatePem = process.env.OFFLINE_UNLOCK_PRIVATE_KEY_PEM;
  if (!privatePem) return false;
  try {
    const publicDer = crypto.createPublicKey(privatePem).export({ type: 'spki', format: 'der' });
    const fingerprint = crypto.createHash('sha256').update(publicDer).digest('hex');
    return fingerprint === OFFLINE_UNLOCK_EMBEDDED_PUBLIC_KEY_SHA256;
  } catch (error) {
    console.error('OFFLINE_UNLOCK_KEY_CHECK_FAILED:', error.message);
    return false;
  }
}

function deriveOfflineUnlockPin(deviceId, tokenId) {
  const privatePem = process.env.OFFLINE_UNLOCK_PRIVATE_KEY_PEM;
  if (!privatePem || !offlineUnlockKeyMatchesEmbedded() || !deviceId || !tokenId) return null;
  // PIN estable, derivado por dispositivo y autorización firmada.
  const digest = crypto.createHmac('sha256', privatePem)
    .update(String(deviceId) + ':' + String(tokenId))
    .digest();
  return String(digest.readUInt32BE(0) % 1000000).padStart(6, '0');
}

function issueOfflineUnlockToken(deviceId, lockCommandId, androidId) {
  const privatePem = process.env.OFFLINE_UNLOCK_PRIVATE_KEY_PEM;
  const boundAndroidId = String(androidId || '').trim();
  if (!privatePem || !offlineUnlockKeyMatchesEmbedded() || !boundAndroidId) return null;
  const payload = {
    v: 1, iss: 'CREDIXCEL-Control', aud: 'CREDIXCEL-Android',
    jti: id(), deviceId, lockCommandId, androidId: boundAndroidId, issuedAt: Date.now()
  };
  const encoded = Buffer.from(JSON.stringify(payload)).toString('base64url');
  const signature = crypto.sign('RSA-SHA256', Buffer.from(encoded), privatePem).toString('base64url');
  return { payload, token: encoded + '.' + signature };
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
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS launcher_hidden BOOLEAN NOT NULL DEFAULT FALSE;
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS config_password_salt TEXT;
    ALTER TABLE devices ADD COLUMN IF NOT EXISTS config_password_hash TEXT;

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
    ALTER TABLE device_commands ADD COLUMN IF NOT EXISTS command_version BIGINT;
    WITH ranked AS (
      SELECT id, ROW_NUMBER() OVER (PARTITION BY device_id ORDER BY created_at ASC, id ASC) AS version
      FROM device_commands WHERE command_version IS NULL
    )
    UPDATE device_commands c SET command_version=ranked.version
    FROM ranked WHERE c.id=ranked.id;
    CREATE INDEX IF NOT EXISTS device_commands_latest_idx
      ON device_commands(device_id, command_version DESC);
    CREATE OR REPLACE FUNCTION credixcel_assign_device_command_version()
    RETURNS trigger LANGUAGE plpgsql AS $credixcel$
    BEGIN
      IF NEW.command_version IS NULL THEN
        PERFORM pg_advisory_xact_lock(hashtext(NEW.device_id));
        SELECT COALESCE(MAX(command_version), 0) + 1
          INTO NEW.command_version
          FROM device_commands WHERE device_id=NEW.device_id;
      END IF;
      RETURN NEW;
    END;
    $credixcel$;
    DROP TRIGGER IF EXISTS credixcel_device_command_version ON device_commands;
    CREATE TRIGGER credixcel_device_command_version
      BEFORE INSERT ON device_commands
      FOR EACH ROW EXECUTE FUNCTION credixcel_assign_device_command_version();
    CREATE INDEX IF NOT EXISTS device_commands_device_status_idx
      ON device_commands(device_id, status, created_at);

    CREATE TABLE IF NOT EXISTS device_recovery_codes (
      id TEXT PRIMARY KEY,
      device_id TEXT NOT NULL REFERENCES devices(id),
      code_hash TEXT UNIQUE NOT NULL,
      created_at TEXT NOT NULL,
      expires_at TEXT NOT NULL,
      used_at TEXT,
      claimed_android_id TEXT
    );
    ALTER TABLE device_recovery_codes ADD COLUMN IF NOT EXISTS claimed_android_id TEXT;
    CREATE INDEX IF NOT EXISTS device_recovery_codes_device_idx
      ON device_recovery_codes(device_id, used_at, expires_at);


    CREATE TABLE IF NOT EXISTS device_offline_unlocks (
      id TEXT PRIMARY KEY,
      device_id TEXT NOT NULL REFERENCES devices(id),
      lock_command_id TEXT NOT NULL UNIQUE REFERENCES device_commands(id),
      token_id TEXT NOT NULL UNIQUE,
      token TEXT NOT NULL,
      token_hash TEXT NOT NULL UNIQUE,
      status TEXT NOT NULL DEFAULT 'ISSUED',
      created_at TEXT NOT NULL,
      consumed_at TEXT,
      consumed_android_id TEXT,
      sync_result TEXT
    );
    CREATE INDEX IF NOT EXISTS device_offline_unlocks_device_status_idx
      ON device_offline_unlocks(device_id, status, created_at DESC);

    CREATE TABLE IF NOT EXISTS device_offline_unlock_attempts (
      device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
      attempts INTEGER NOT NULL DEFAULT 0,
      window_started_at BIGINT NOT NULL DEFAULT 0,
      blocked_until BIGINT NOT NULL DEFAULT 0,
      updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS device_config_password_attempts (
      device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
      attempts INTEGER NOT NULL DEFAULT 0,
      window_started_at BIGINT NOT NULL DEFAULT 0,
      blocked_until BIGINT NOT NULL DEFAULT 0,
      updated_at TEXT NOT NULL
    );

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


app.post('/api/admin/devices/:id/config-password', admin, async (req, res, next) => {
  try {
    const password = String(req.body?.password || '');
    if (password.length < 8 || password.length > 128) {
      return res.status(400).json({ error: 'La contraseña debe tener entre 8 y 128 caracteres.' });
    }
    const salt = crypto.randomBytes(16).toString('hex');
    const passwordHash = hashConfigPassword(password, salt);
    const result = await pool.query(
      'UPDATE devices SET config_password_salt=$1, config_password_hash=$2, updated_at=$3 WHERE id=$4',
      [salt, passwordHash, now(), req.params.id]
    );
    if (!result.rowCount) return res.status(404).json({ error: 'Equipo no encontrado.' });
    await audit('DEVICE_CONFIG_PASSWORD_CHANGED', 'device', req.params.id, 'Contraseña administrativa individual actualizada');
    res.json({ saved: true, configured: true });
  } catch (e) { next(e); }
});

app.post('/api/device/config/verify', async (req, res, next) => {
  let client;
  let transactionStarted = false;
  try {
    const { deviceId, deviceToken, password } = req.body || {};
    if (!deviceId || !deviceToken || typeof password !== 'string') {
      return res.status(400).json({ error: 'Credenciales incompletas.' });
    }
    if (password.length < 8 || password.length > 128) {
      return res.status(400).json({ error: 'La contraseña debe tener entre 8 y 128 caracteres.' });
    }

    // Serialize verification per device and persist throttling across server restarts.
    client = await pool.connect();
    await client.query('BEGIN');
    transactionStarted = true;
    const result = await client.query(
      'SELECT config_password_salt, config_password_hash FROM devices WHERE id=$1 AND device_token=$2 FOR UPDATE',
      [deviceId, deviceToken]
    );
    const row = result.rows[0];
    if (!row) {
      await client.query('ROLLBACK');
      transactionStarted = false;
      return res.status(401).json({ error: 'Dispositivo no autorizado.' });
    }
    if (!row.config_password_hash || !row.config_password_salt) {
      await client.query('ROLLBACK');
      transactionStarted = false;
      return res.status(409).json({ error: 'El administrador todavía no configuró la contraseña de este equipo.' });
    }

    const timestamp = Date.now();
    await client.query(
      `INSERT INTO device_config_password_attempts(device_id, attempts, window_started_at, blocked_until, updated_at)
       VALUES($1, 0, $2, 0, $3) ON CONFLICT(device_id) DO NOTHING`,
      [deviceId, timestamp, now()]
    );
    const attemptResult = await client.query(
      'SELECT attempts, window_started_at, blocked_until FROM device_config_password_attempts WHERE device_id=$1 FOR UPDATE',
      [deviceId]
    );
    let attempts = Number(attemptResult.rows[0].attempts);
    let windowStartedAt = Number(attemptResult.rows[0].window_started_at);
    const blockedUntil = Number(attemptResult.rows[0].blocked_until);
    if (blockedUntil > timestamp) {
      await client.query('ROLLBACK');
      transactionStarted = false;
      return res.status(429).json({
        error: 'Demasiados intentos. Acceso temporalmente bloqueado.',
        retryAfterSeconds: Math.ceil((blockedUntil - timestamp) / 1000)
      });
    }

    const windowMs = 15 * 60 * 1000;
    if (!windowStartedAt || timestamp - windowStartedAt >= windowMs || timestamp < windowStartedAt) {
      attempts = 0;
      windowStartedAt = timestamp;
    }

    const actual = Buffer.from(hashConfigPassword(password, row.config_password_salt), 'hex');
    const expected = Buffer.from(row.config_password_hash, 'hex');
    const valid = actual.length === expected.length && crypto.timingSafeEqual(actual, expected);

    if (!valid) {
      attempts += 1;
      const isBlocked = attempts >= 5;
      const nextBlockedUntil = isBlocked ? timestamp + windowMs : 0;
      await client.query(
        'UPDATE device_config_password_attempts SET attempts=$1, window_started_at=$2, blocked_until=$3, updated_at=$4 WHERE device_id=$5',
        [attempts, windowStartedAt, nextBlockedUntil, now(), deviceId]
      );
      await client.query(
        'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
        [id(), 'DEVICE_CONFIG_PASSWORD_REJECTED', 'device', deviceId, 'Intento de acceso administrativo rechazado', now()]
      );
      await client.query('COMMIT');
      transactionStarted = false;
      if (isBlocked) {
        return res.status(429).json({
          error: 'Demasiados intentos. Acceso bloqueado durante 15 minutos.',
          retryAfterSeconds: 900
        });
      }
      return res.status(403).json({ error: 'Contraseña incorrecta.' });
    }

    await client.query(
      'UPDATE device_config_password_attempts SET attempts=0, window_started_at=$1, blocked_until=0, updated_at=$2 WHERE device_id=$3',
      [timestamp, now(), deviceId]
    );
    await client.query(
      'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
      [id(), 'DEVICE_CONFIG_PASSWORD_ACCEPTED', 'device', deviceId, 'Acceso administrativo autorizado', now()]
    );
    await client.query('COMMIT');
    transactionStarted = false;
    res.json({ valid: true });
  } catch (e) {
    if (transactionStarted && client) await client.query('ROLLBACK').catch(() => {});
    next(e);
  } finally {
    if (client) client.release();
  }
});

app.post('/api/admin/devices/:id/visibility', admin, async (req, res, next) => {
  try {
    const visible = req.body?.visible;
    if (typeof visible !== 'boolean') return res.status(400).json({ error: 'visible debe ser true o false.' });
    if (!firebaseMessaging) return res.status(503).json({ error: 'Firebase Cloud Messaging no está configurado.' });
    const found = await pool.query('SELECT id, fcm_token, enrollment_complete FROM devices WHERE id=$1', [req.params.id]);
    const device = found.rows[0];
    if (!device) return res.status(404).json({ error: 'Equipo no encontrado.' });
    if (!device.enrollment_complete || !device.fcm_token) {
      return res.status(409).json({ error: 'Se requiere enrolamiento confirmado y token FCM registrado.' });
    }
    const action = visible ? 'SHOW_APP' : 'HIDE_APP';
    const pending = await pool.query(
      "SELECT id FROM device_commands WHERE device_id=$1 AND action IN ('HIDE_APP','SHOW_APP') AND status IN ('SENT','PROCESSING') LIMIT 1",
      [device.id]
    );
    if (pending.rowCount) return res.status(409).json({ error: 'Ya existe una orden de visibilidad pendiente.' });
    const commandId = id();
    await pool.query(
      'INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at) VALUES($1,$2,$3,$4,$5,$5)',
      [commandId, device.id, action, 'SENT', now()]
    );
    try {
      await firebaseMessaging.send({
        token: device.fcm_token,
        data: { commandId, deviceId: device.id, action },
        android: { priority: 'high' }
      });
      await audit(visible ? 'DEVICE_APP_SHOW_SENT' : 'DEVICE_APP_HIDE_SENT', 'device', device.id, commandId);
      res.json({ queued: true, commandId, action, message: visible ? 'Orden para mostrar el icono enviada.' : 'Orden para ocultar el icono enviada.' });
    } catch (sendError) {
      await pool.query("UPDATE device_commands SET status='FAILED', completed_at=$1, result=$2 WHERE id=$3",
        [now(), String(sendError.message).slice(0, 500), commandId]);
      throw sendError;
    }
  } catch (e) { next(e); }
});

app.post('/api/admin/devices/:id/recovery-code', admin, async (req, res, next) => {
  try {
    const found = await pool.query(
      'SELECT id, enrollment_complete FROM devices WHERE id=$1',
      [req.params.id]
    );
    const device = found.rows[0];
    if (!device) return res.status(404).json({ error: 'Equipo no encontrado.' });
    if (device.enrollment_complete) {
      return res.status(409).json({ error: 'El equipo ya tiene enrolamiento confirmado; no necesita migración.' });
    }

    const code = crypto.randomBytes(8).toString('hex').toUpperCase();
    const createdAt = now();
    const expiresAt = new Date(Date.now() + 15 * 60 * 1000).toISOString();
    await pool.query(
      'UPDATE device_recovery_codes SET used_at=$1 WHERE device_id=$2 AND used_at IS NULL',
      [createdAt, device.id]
    );
    await pool.query(
      'INSERT INTO device_recovery_codes(id,device_id,code_hash,created_at,expires_at) VALUES($1,$2,$3,$4,$5)',
      [id(), device.id, hashRecoveryCode(code), createdAt, expiresAt]
    );
    await audit('DEVICE_RECOVERY_CODE_ISSUED', 'device', device.id, 'Código temporal de migración a producción emitido');
    res.json({
      code,
      expiresAt,
      message: 'Código de un solo uso. Vence en 15 minutos y solo autoriza este equipo del panel principal.'
    });
  } catch (e) { next(e); }
});

app.post('/api/device/recovery/claim', async (req, res, next) => {
  const client = await pool.connect();
  try {
    const {
      recoveryCode, androidId, deviceName, fcmToken, deviceOwner, adminActive
    } = req.body || {};
    const normalizedCode = String(recoveryCode || '').trim().toUpperCase();
    const normalizedAndroidId = String(androidId || '').trim();
    if (!/^[A-F0-9]{16}$/.test(normalizedCode) || !normalizedAndroidId || normalizedAndroidId === 'unknown' || !fcmToken) {
      return res.status(400).json({ error: 'Código de recuperación o identidad del dispositivo incompletos.' });
    }
    if (deviceOwner !== true || adminActive !== true) {
      return res.status(409).json({ error: 'La recuperación requiere Device Owner y administrador Android activos.' });
    }

    await client.query('BEGIN');
    const lookup = await client.query(
      `SELECT rc.id AS recovery_id, rc.device_id, rc.expires_at, rc.used_at,
              rc.claimed_android_id, d.android_id, d.device_token, d.enrollment_complete
       FROM device_recovery_codes rc
       JOIN devices d ON d.id=rc.device_id
       WHERE rc.code_hash=$1
       LIMIT 1
       FOR UPDATE OF rc, d`,
      [hashRecoveryCode(normalizedCode)]
    );
    const row = lookup.rows[0];
    if (!row) {
      await client.query('ROLLBACK');
      return res.status(401).json({ error: 'Código inválido.' });
    }
    // If the server committed but the response was lost, the same physical device
    // may safely retry and receive its already-issued production credentials.
    if (row.used_at) {
      if (row.claimed_android_id !== normalizedAndroidId || !row.device_token || !row.enrollment_complete) {
        await client.query('ROLLBACK');
        return res.status(401).json({ error: 'Código ya utilizado por otro dispositivo o recuperación incompleta.' });
      }
      await client.query(
        'UPDATE devices SET fcm_token=$1, updated_at=$2 WHERE id=$3',
        [String(fcmToken), now(), row.device_id]
      );
      await client.query('COMMIT');
      return res.json({
        recovered: true,
        deviceId: row.device_id,
        deviceToken: row.device_token,
        enrollmentComplete: true,
        alreadyRecovered: true
      });
    }
    if (new Date(row.expires_at).getTime() <= Date.now()) {
      await client.query('ROLLBACK');
      return res.status(401).json({ error: 'Código vencido.' });
    }
    if (row.enrollment_complete) {
      await client.query('ROLLBACK');
      return res.status(409).json({ error: 'El equipo ya completó el enrolamiento.' });
    }
    if (row.android_id && row.android_id !== normalizedAndroidId) {
      await client.query('ROLLBACK');
      return res.status(403).json({ error: 'El código fue emitido para otro Android ID.' });
    }
    const duplicate = await client.query(
      'SELECT id FROM devices WHERE android_id=$1 AND id<>$2 LIMIT 1',
      [normalizedAndroidId, row.device_id]
    );
    if (duplicate.rowCount) {
      await client.query('ROLLBACK');
      return res.status(409).json({ error: 'Este Android ID ya está asociado a otro registro de producción; requiere revisión administrativa.' });
    }

    const newDeviceToken = crypto.randomBytes(32).toString('hex');
    const completedAt = now();
    await client.query(
      `UPDATE devices
       SET device_token=$1, fcm_token=$2, android_id=$3,
           device_name=COALESCE(NULLIF($4,''), device_name),
           enrollment_complete=TRUE, device_owner_confirmed=TRUE,
           enrollment_completed_at=COALESCE(enrollment_completed_at,$5),
           updated_at=$5
       WHERE id=$6`,
      [newDeviceToken, String(fcmToken), normalizedAndroidId, String(deviceName || '').slice(0,160), completedAt, row.device_id]
    );
    await client.query(
      'UPDATE device_recovery_codes SET used_at=$1, claimed_android_id=$2 WHERE id=$3',
      [completedAt, normalizedAndroidId, row.recovery_id]
    );
    await client.query(
      'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
      [id(), 'DEVICE_RECOVERED_TO_PRODUCTION', 'device', row.device_id, 'Credenciales rotadas mediante código temporal; Device Owner y FCM confirmados', completedAt]
    );
    await client.query(
      'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
      [id(), 'DEVICE_ENROLLMENT_COMPLETED', 'device', row.device_id, completedAt, completedAt]
    );
    await client.query('COMMIT');
    res.json({
      recovered: true,
      deviceId: row.device_id,
      deviceToken: newDeviceToken,
      enrollmentComplete: true
    });
  } catch (e) {
    await client.query('ROLLBACK').catch(() => {});
    next(e);
  } finally {
    client.release();
  }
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
      `UPDATE device_commands c SET status='PROCESSING'
       WHERE c.id=$1 AND c.device_id=$2 AND c.status='SENT'
         AND (
           c.action NOT IN ('LOCK_DEVICE','UNLOCK_DEVICE')
           OR c.command_version = (
             SELECT MAX(latest.command_version) FROM device_commands latest
             WHERE latest.device_id=c.device_id
               AND latest.action IN ('LOCK_DEVICE','UNLOCK_DEVICE')
               AND latest.status IN ('SENT','PROCESSING')
           )
         )
       RETURNING c.id, c.action, c.payload, c.command_version`,
      [commandId, deviceId]
    );
    if (!result.rowCount) return res.status(404).json({ error: 'Orden no disponible o reemplazada por una orden más reciente.' });
    res.json({
      commandId: result.rows[0].id,
      action: result.rows[0].action,
      commandVersion: Number(result.rows[0].command_version),
      authorization: result.rows[0].payload?.authorization || null
    });
  } catch (e) { next(e); }
});

app.post('/api/device/commands/ack', async (req, res, next) => {
  const client = await pool.connect();
  try {
    const { deviceId, deviceToken, commandId, success, result = '' } = req.body || {};
    const device = await client.query(
      'SELECT id FROM devices WHERE id=$1 AND device_token=$2',
      [deviceId, deviceToken]
    );
    if (!device.rowCount) {
      client.release();
      return res.status(401).json({ error: 'Dispositivo no autorizado.' });
    }

    const ok = success === true;
    const finalStatus = ok ? 'EXECUTED' : 'FAILED';
    const safeResult = String(result).slice(0, 500);
    await client.query('BEGIN');

    // Serialize ACK retries. Command status and every resulting side effect commit together.
    const command = await client.query(
      'SELECT action, status, result, command_version FROM device_commands WHERE id=$1 AND device_id=$2 FOR UPDATE',
      [commandId, deviceId]
    );
    if (!command.rowCount) {
      await client.query('ROLLBACK');
      client.release();
      return res.status(404).json({ error: 'Orden no encontrada.' });
    }

    if (command.rows[0].status !== 'PROCESSING') {
      if (command.rows[0].status === finalStatus && command.rows[0].result === safeResult) {
        await client.query('COMMIT');
        client.release();
        return res.json({ acknowledged: true, status: finalStatus, idempotent: true });
      }
      await client.query('ROLLBACK');
      client.release();
      return res.status(409).json({ error: 'La orden ya fue finalizada con otro resultado.' });
    }

    const action = command.rows[0].action;
    if (action === 'LOCK_DEVICE' || action === 'UNLOCK_DEVICE') {
      const latest = await client.query(
        `SELECT id FROM device_commands
         WHERE device_id=$1 AND action IN ('LOCK_DEVICE','UNLOCK_DEVICE')
           AND status IN ('SENT','PROCESSING')
         ORDER BY command_version DESC LIMIT 1`,
        [deviceId]
      );
      if (!latest.rowCount || latest.rows[0].id !== commandId) {
        await client.query(
          "UPDATE device_commands SET status='SUPERSEDED', completed_at=$1, result='ACK_IGNORED_OLDER_COMMAND' WHERE id=$2 AND status='PROCESSING'",
          [now(), commandId]
        );
        await client.query('COMMIT');
        client.release();
        return res.status(409).json({ error: 'ACK ignorado: existe una orden más reciente para este equipo.', superseded: true });
      }
    }
    // Validate unlock preconditions before finalizing the command. Any later error rolls
    // the entire transaction back, leaving PROCESSING so the device can safely retry.
    if (ok && action === 'UNLOCK_DEVICE') {
      const activeContract = await client.query(
        "SELECT id FROM contracts WHERE device_id=$1 AND status='ACTIVE' ORDER BY created_at DESC, id DESC LIMIT 1",
        [deviceId]
      );
      const currentDevice = await client.query(
        'SELECT status FROM devices WHERE id=$1 FOR UPDATE',
        [deviceId]
      );
      if (!activeContract.rowCount || !currentDevice.rowCount || currentDevice.rows[0].status !== 'LOCKED') {
        const reason = !activeContract.rowCount
          ? 'Contrato ya no está ACTIVE; liberación rechazada.'
          : 'El dispositivo ya no está confirmado como LOCKED; liberación rechazada.';
        await client.query(
          "UPDATE device_commands SET status='FAILED', completed_at=$1, result=$2 WHERE id=$3",
          [now(), reason, commandId]
        );
        await client.query(
          'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
          [id(), 'DEVICE_UNLOCK_REJECTED', 'device', deviceId, reason, now()]
        );
        await client.query('COMMIT');
        client.release();
        return res.status(409).json({ error: reason });
      }
    }

    await client.query(
      'UPDATE device_commands SET status=$1, completed_at=$2, result=$3 WHERE id=$4',
      [finalStatus, now(), safeResult, commandId]
    );

    if (ok && action === 'HIDE_APP') {
      await client.query('UPDATE devices SET launcher_hidden=TRUE, updated_at=$1 WHERE id=$2', [now(), deviceId]);
    }
    if (ok && action === 'SHOW_APP') {
      await client.query('UPDATE devices SET launcher_hidden=FALSE, updated_at=$1 WHERE id=$2', [now(), deviceId]);
    }

    if (ok && action === 'LOCK_DEVICE') {
      await client.query(
        "UPDATE devices SET status='LOCKED', message='Pantalla administrativa CREDIXCEL confirmada por el dispositivo', updated_at=$1 WHERE id=$2",
        [now(), deviceId]
      );
      await client.query(
        'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
        [id(), 'DEVICE_LOCKED_REMOTE', 'device', deviceId, commandId, now()]
      );
      const revoked = await client.query(
        "UPDATE device_offline_unlocks SET status='REVOKED', sync_result='SUPERSEDED_BY_NEW_LOCK' WHERE device_id=$1 AND status='ISSUED'",
        [deviceId]
      );
      if (revoked.rowCount) {
        await client.query(
          'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
          [id(), 'DEVICE_OFFLINE_UNLOCK_REVOKED', 'device', deviceId,
            JSON.stringify({ reason: 'SUPERSEDED_BY_NEW_LOCK', count: revoked.rowCount, lockCommandId: commandId }), now()]
        );
      }

      const activeContract = await client.query(
        "SELECT id FROM contracts WHERE device_id=$1 AND status='ACTIVE' ORDER BY created_at DESC, id DESC LIMIT 1",
        [deviceId]
      );
      const registeredDevice = await client.query(
        'SELECT android_id FROM devices WHERE id=$1 FOR UPDATE',
        [deviceId]
      );
      if (!activeContract.rowCount) {
        await client.query(
          'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
          [id(), 'DEVICE_OFFLINE_UNLOCK_NOT_ISSUED', 'device', deviceId,
            'No existe un contrato ACTIVE asociado al equipo al confirmar el bloqueo.', now()]
        );
      } else {
        const authorization = issueOfflineUnlockToken(deviceId, commandId, registeredDevice.rows[0]?.android_id);
        if (authorization) {
          const tokenHash = crypto.createHash('sha256').update(authorization.token).digest('hex');
          const insertedAuthorization = await client.query(
            `INSERT INTO device_offline_unlocks
               (id,device_id,lock_command_id,token_id,token,token_hash,status,created_at)
             VALUES($1,$2,$3,$4,$5,$6,'ISSUED',$7)
             ON CONFLICT(lock_command_id) DO NOTHING
             RETURNING id`,
            [id(), deviceId, commandId, authorization.payload.jti, authorization.token, tokenHash, now()]
          );
          if (insertedAuthorization.rowCount) {
            await client.query(
              'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
              [id(), 'DEVICE_OFFLINE_UNLOCK_ISSUED', 'device', deviceId, commandId, now()]
            );
          } else {
            await client.query(
              'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
              [id(), 'DEVICE_OFFLINE_UNLOCK_DUPLICATE_SUPPRESSED', 'device', deviceId, commandId, now()]
            );
          }
        } else {
          await client.query(
            'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
            [id(), 'DEVICE_OFFLINE_UNLOCK_NOT_ISSUED', 'device', deviceId,
              'Falta una clave privada válida que coincida con la clave pública de la APK o el Android ID registrado; no se emitió autorización.', now()]
          );
        }
      }
    } else if (ok && action === 'UNLOCK_DEVICE') {
      await client.query(
        "UPDATE devices SET status='ACTIVE', message='Liberación administrativa CREDIXCEL confirmada por el dispositivo', updated_at=$1 WHERE id=$2",
        [now(), deviceId]
      );
      const revoked = await client.query(
        "UPDATE device_offline_unlocks SET status='REVOKED', sync_result='REVOKED_BY_REMOTE_UNLOCK' WHERE device_id=$1 AND status='ISSUED'",
        [deviceId]
      );
      await client.query(
        'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
        [id(), 'DEVICE_UNLOCKED_REMOTE', 'device', deviceId, commandId, now()]
      );
      if (revoked.rowCount) {
        await client.query(
          'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
          [id(), 'DEVICE_OFFLINE_UNLOCK_REVOKED', 'device', deviceId,
            JSON.stringify({ reason: 'REVOKED_BY_REMOTE_UNLOCK', count: revoked.rowCount, unlockCommandId: commandId }), now()]
        );
      }
    } else if (ok && action === 'PING') {
      await client.query(
        'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
        [id(), 'DEVICE_PING_ACKNOWLEDGED', 'device', deviceId, commandId, now()]
      );
    } else if (ok && action === 'AUTHORIZE_FACTORY_RESET') {
      await client.query(
        'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
        [id(), 'FACTORY_RESET_AUTHORIZATION_EXECUTED', 'device', deviceId,
          'commandId=' + commandId + '; result=' + safeResult, now()]
      );
    } else if (!ok) {
      await client.query(
        'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
        [id(), 'DEVICE_COMMAND_FAILED', 'device', deviceId, safeResult, now()]
      );
    }

    await client.query('COMMIT');
    client.release();
    res.json({ acknowledged: true, status: finalStatus });
  } catch (e) {
    await client.query('ROLLBACK').catch(() => {});
    client.release();
    next(e);
  }
});

app.post('/api/device/offline-unlock/pending', async (req, res, next) => {
  try {
    const { deviceId, deviceToken, androidId } = req.body || {};
    if (!deviceId || !deviceToken || !androidId) {
      return res.status(400).json({ error: 'Faltan credenciales del dispositivo.' });
    }
    const found = await pool.query(
      `SELECT d.id, d.status, d.android_id, a.token, a.token_id, a.lock_command_id
       FROM devices d
       JOIN device_offline_unlocks a ON a.device_id=d.id AND a.status='ISSUED'
       WHERE d.id=$1 AND d.device_token=$2
       ORDER BY a.created_at DESC LIMIT 1`,
      [deviceId, deviceToken]
    );
    const authorization = found.rows[0];
    if (!authorization) return res.status(404).json({ available: false });
    if (authorization.status !== 'LOCKED' ||
        !authorization.android_id ||
        String(androidId).trim() !== String(authorization.android_id).trim()) {
      return res.status(403).json({ error: 'La autorización no corresponde al equipo enrolado y bloqueado.' });
    }
    const latest = await pool.query(
      `SELECT id, action FROM device_commands
       WHERE device_id=$1
         AND action IN ('LOCK_DEVICE','UNLOCK_DEVICE')
         AND status='EXECUTED'
       ORDER BY created_at DESC, id DESC LIMIT 1`,
      [deviceId]
    );
    if (!latest.rowCount || latest.rows[0].action !== 'LOCK_DEVICE' ||
        latest.rows[0].id !== authorization.lock_command_id) {
      return res.status(409).json({ error: 'La autorización ya no corresponde al último bloqueo confirmado.' });
    }
    const pin = deriveOfflineUnlockPin(deviceId, authorization.token_id);
    if (!pin) return res.status(503).json({ error: 'No se pudo derivar el PIN offline.' });
    res.set('Cache-Control', 'no-store');
    return res.json({ available: true, token: authorization.token, pin,
      tokenId: authorization.token_id, lockCommandId: authorization.lock_command_id });
  } catch (e) { next(e); }
});

app.post('/api/device/offline-unlock/redeem', async (req, res, next) => {
  const client = await pool.connect();
  try {
    const { deviceId, deviceToken, token, androidId } = req.body || {};
    if (!deviceId || !deviceToken || typeof token !== 'string' || !androidId) {
      return res.status(400).json({ error: 'Faltan credenciales o datos de la autorización manual.' });
    }
    if (token.length > 4096) return res.status(413).json({ error: 'Autorización demasiado larga.' });

    // Authenticate and serialize attempts on the device row. The persistent throttle
    // runs before Android ID comparison so mismatched identities count toward lockout.
    await client.query('BEGIN');
    const deviceAuth = await client.query(
      'SELECT id, android_id FROM devices WHERE id=$1 AND device_token=$2 FOR UPDATE',
      [deviceId, deviceToken]
    );
    if (!deviceAuth.rowCount) {
      await client.query('ROLLBACK');
      return res.status(401).json({ error: 'Dispositivo no autorizado.' });
    }
    const registeredAndroidId = String(deviceAuth.rows[0].android_id || '').trim();

    // Persistent per-device throttle: six attempts per 15-minute window.
    // A request during an active block is rejected without changing counters or audit.
    const attemptNow = Date.now();
    const priorAttempt = await client.query(
      'SELECT attempts, window_started_at, blocked_until FROM device_offline_unlock_attempts WHERE device_id=$1 FOR UPDATE',
      [deviceId]
    );
    const prior = priorAttempt.rows[0];
    if (Number(prior?.blocked_until || 0) > attemptNow) {
      await client.query('COMMIT');
      return res.status(429).json({ error: 'Demasiados intentos. Espera 15 minutos antes de volver a intentarlo.' });
    }

    const windowExpired = !prior || attemptNow - Number(prior.window_started_at) >= 900000;
    const attempts = windowExpired ? 1 : Number(prior.attempts) + 1;
    const windowStartedAt = windowExpired ? attemptNow : Number(prior.window_started_at);
    const blockedUntil = attempts >= 6 ? attemptNow + 900000 : 0;
    await client.query(
      `INSERT INTO device_offline_unlock_attempts(device_id, attempts, window_started_at, blocked_until, updated_at)
       VALUES($1, $2, $3, $4, $5)
       ON CONFLICT(device_id) DO UPDATE SET
         attempts=EXCLUDED.attempts,
         window_started_at=EXCLUDED.window_started_at,
         blocked_until=EXCLUDED.blocked_until,
         updated_at=EXCLUDED.updated_at`,
      [deviceId, attempts, windowStartedAt, blockedUntil, now()]
    );
    if (attempts === 6) {
      await client.query(
        'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
        [id(), 'DEVICE_OFFLINE_UNLOCK_RATE_LIMITED', 'device', deviceId,
          'Intentos de autorización offline excedidos; bloqueo temporal aplicado', now()]
      );
    }
    await client.query('COMMIT');

    if (blockedUntil > attemptNow) {
      return res.status(429).json({ error: 'Demasiados intentos. Espera 15 minutos antes de volver a intentarlo.' });
    }

    if (!registeredAndroidId || String(androidId).trim() !== registeredAndroidId) {
      await audit('DEVICE_OFFLINE_UNLOCK_ANDROID_ID_MISMATCH', 'device', deviceId,
        'El Android ID presentado no coincide con el registrado durante el enrolamiento.');
      return res.status(403).json({ error: 'La autorización debe sincronizarse desde el Android ID enrolado originalmente.' });
    }

    const parts = token.split('.');
    if (parts.length !== 2 || !/^[A-Za-z0-9_-]+$/.test(parts[0]) || !/^[A-Za-z0-9_-]+$/.test(parts[1])) {
      return res.status(400).json({ error: 'Formato de autorización inválido.' });
    }
    let payload;
    try {
      payload = JSON.parse(Buffer.from(parts[0], 'base64url').toString('utf8'));
    } catch {
      return res.status(400).json({ error: 'Contenido de autorización inválido.' });
    }

    // Verify the actual RSA signature, not just the presence of a matching database row.
    // No expiration is applied: an issued authorization remains usable after days offline.
    try {
      const privatePem = process.env.OFFLINE_UNLOCK_PRIVATE_KEY_PEM;
      if (!privatePem) return res.status(503).json({ error: 'La validación de autorizaciones offline no está configurada.' });
      const publicKey = crypto.createPublicKey(privatePem);
      const validSignature = crypto.verify(
        'RSA-SHA256',
        Buffer.from(parts[0]),
        publicKey,
        Buffer.from(parts[1], 'base64url')
      );
      if (!validSignature) return res.status(401).json({ error: 'Firma de autorización inválida.' });
    } catch (keyError) {
      console.error('OFFLINE_UNLOCK_SIGNATURE_CONFIGURATION_ERROR:', keyError.message);
      return res.status(503).json({ error: 'No se pudo validar la firma de la autorización.' });
    }

    const issuedAt = Number(payload?.issuedAt);
    if (!Number.isFinite(issuedAt) || issuedAt <= 0 || issuedAt > Date.now() + 5 * 60 * 1000 ||
        payload.v !== 1 || payload.iss !== 'CREDIXCEL-Control' ||
        payload.aud !== 'CREDIXCEL-Android' || payload.deviceId !== deviceId ||
        typeof payload.lockCommandId !== 'string' || !payload.lockCommandId ||
        typeof payload.jti !== 'string' || !payload.jti ||
        typeof payload.androidId !== 'string' || payload.androidId !== registeredAndroidId ||
        payload.androidId !== String(androidId).trim()) {
      return res.status(401).json({ error: 'La autorización no corresponde a este equipo o tiene datos inválidos.' });
    }

    const tokenHash = crypto.createHash('sha256').update(token).digest('hex');
    await client.query('BEGIN');
    const found = await client.query(
      `SELECT a.*, d.device_token, d.status AS device_status
       FROM device_offline_unlocks a
       JOIN devices d ON d.id=a.device_id
       WHERE a.device_id=$1 AND a.token_hash=$2
       FOR UPDATE OF a, d`,
      [deviceId, tokenHash]
    );
    const authorization = found.rows[0];
    if (!authorization || authorization.device_token !== deviceToken || authorization.token !== token ||
        payload.lockCommandId !== authorization.lock_command_id || payload.jti !== authorization.token_id) {
      await client.query('ROLLBACK');
      await audit('DEVICE_OFFLINE_UNLOCK_REJECTED', 'device', deviceId, 'Autorización inexistente, alterada o no vinculada al bloqueo registrado');
      return res.status(401).json({ error: 'Autorización inválida o perteneciente a otro equipo.' });
    }

    // A token is valid only for the latest remotely confirmed lock; a later remote unlock
    // or a newer lock permanently invalidates authorizations from earlier lock cycles.
    const latestConfirmedCommand = await client.query(
      `SELECT id, action FROM device_commands
       WHERE device_id=$1 AND action IN ('LOCK_DEVICE','UNLOCK_DEVICE') AND status='EXECUTED'
       ORDER BY created_at DESC, id DESC LIMIT 1`,
      [deviceId]
    );
    if (!latestConfirmedCommand.rowCount ||
        latestConfirmedCommand.rows[0].action !== 'LOCK_DEVICE' ||
        latestConfirmedCommand.rows[0].id !== authorization.lock_command_id) {
      await client.query(
        "UPDATE device_offline_unlocks SET status='REVOKED', sync_result='STALE_LOCK_COMMAND' WHERE id=$1 AND status='ISSUED'",
        [authorization.id]
      );
      await client.query('COMMIT');
      await audit('DEVICE_OFFLINE_UNLOCK_REJECTED', 'device', deviceId,
        JSON.stringify({ reason: 'STALE_LOCK_COMMAND', lockCommandId: authorization.lock_command_id }));
      return res.status(409).json({ error: 'La autorización pertenece a un bloqueo anterior y ya no está vigente.' });
    }

    const contract = await client.query(
      "SELECT id FROM contracts WHERE device_id=$1 AND status='ACTIVE' ORDER BY created_at DESC, id DESC LIMIT 1",
      [deviceId]
    );
    const contractActive = Boolean(contract.rowCount);

    if (authorization.status === 'CONSUMED') {
      if (authorization.consumed_android_id !== String(androidId)) {
        await client.query('ROLLBACK');
        return res.status(409).json({ error: 'La autorización ya fue utilizada por otro dispositivo.' });
      }
      // Idempotent retry after a lost HTTP response. Re-evaluate contract status now.
      if (contractActive) {
        await client.query(
          "UPDATE devices SET status='ACTIVE', message='Liberación manual offline sincronizada; contrato ACTIVE confirmado', updated_at=$1 WHERE id=$2",
          [now(), deviceId]
        );
      }
      await client.query(
        'UPDATE device_offline_unlock_attempts SET attempts=0, window_started_at=$1, blocked_until=0, updated_at=$2 WHERE device_id=$3',
        [Date.now(), now(), deviceId]
      );
      await client.query('COMMIT');
      return res.json({
        accepted: true, idempotent: true, contractActive,
        deviceStatus: contractActive ? 'ACTIVE' : 'MANUAL_UNLOCK_PENDING_REVIEW',
        message: contractActive
          ? 'Liberación manual sincronizada; contrato ACTIVE confirmado.'
          : 'El equipo permanece liberado localmente; el contrato requiere revisión y el servidor no lo marca ACTIVE.'
      });
    }
    if (authorization.status !== 'ISSUED') {
      await client.query('ROLLBACK');
      return res.status(409).json({ error: 'La autorización ya no está disponible.' });
    }
    if (authorization.device_status !== 'LOCKED') {
      await client.query('ROLLBACK');
      return res.status(409).json({ error: 'El equipo ya no está confirmado como bloqueado; la autorización no puede utilizarse.' });
    }

    const completedAt = now();
    await client.query(
      `UPDATE device_offline_unlocks
       SET status='CONSUMED', consumed_at=$1, consumed_android_id=$2, sync_result=$3
       WHERE id=$4 AND status='ISSUED'`,
      [completedAt, String(androidId).slice(0, 160), contractActive ? 'ACTIVE' : 'CONTRACT_NOT_ACTIVE', authorization.id]
    );
    if (contractActive) {
      await client.query(
        "UPDATE devices SET status='ACTIVE', message='Liberación manual offline validada y sincronizada; contrato ACTIVE', updated_at=$1 WHERE id=$2",
        [completedAt, deviceId]
      );
    } else {
      await client.query(
        "UPDATE devices SET message='Liberación manual local sincronizada; contrato pendiente de revisión administrativa', updated_at=$1 WHERE id=$2",
        [completedAt, deviceId]
      );
    }
    await client.query(
      'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
      [id(), contractActive ? 'DEVICE_OFFLINE_UNLOCK_CONFIRMED' : 'DEVICE_OFFLINE_UNLOCK_CONTRACT_REVIEW',
       'device', deviceId, JSON.stringify({ lockCommandId: authorization.lock_command_id, tokenId: authorization.token_id, contractActive }), completedAt]
    );
    await client.query(
      'UPDATE device_offline_unlock_attempts SET attempts=0, window_started_at=$1, blocked_until=0, updated_at=$2 WHERE device_id=$3',
      [Date.now(), completedAt, deviceId]
    );
    await client.query('COMMIT');
    res.json({
      accepted: true, idempotent: false, contractActive,
      deviceStatus: contractActive ? 'ACTIVE' : 'MANUAL_UNLOCK_PENDING_REVIEW',
      message: contractActive
        ? 'Liberación manual sincronizada; contrato ACTIVE confirmado.'
        : 'Autorización consumida. El equipo permanece liberado localmente; el contrato requiere revisión y el servidor no lo marcará ACTIVE.'
    });
  } catch (e) {
    await client.query('ROLLBACK').catch(() => {});
    next(e);
  } finally {
    client.release();
  }
});


// EFRP administrative allowlist is read only from protected Render environment configuration.
app.post('/api/device/efrp/config', async (req, res, next) => {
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
    const accountEntries = raw.split(',').map(value => value.trim());
    if (accountEntries.length !== 1 || !/^[0-9]{10,30}$/.test(accountEntries[0])) {
      await audit('DEVICE_EFRP_CONFIG_REJECTED', 'device', device.id,
        'Configuración EFRP rechazada: se requiere exactamente una cuenta administrativa válida; identificadores omitidos');
      console.error('EFRP configuration rejected: exactly one valid administrative account is required.');
      return res.status(503).json({ configured: false, enabled: false, accounts: [],
        error: 'EFRP requiere exactamente una cuenta Google administrativa válida.' });
    }
    const accounts = accountEntries;

    await audit('DEVICE_EFRP_CONFIG_DELIVERED', 'device', device.id,
      'Una cuenta administrativa EFRP entregada a dispositivo enrolado; identificadores omitidos');
    res.json({ configured: true, enabled: true, accounts });
  } catch (e) { next(e); }
});

// Device-reported acknowledgement after DevicePolicyManager read-back; no Google account IDs are stored.
app.post('/api/device/efrp/ack', async (req, res, next) => {
  res.set('Cache-Control', 'no-store');
  try {
    const { deviceId, deviceToken, androidId, enabled, accountCount, applied } = req.body || {};
    if (!deviceId || !deviceToken || !androidId || typeof enabled !== 'boolean' ||
        typeof applied !== 'boolean' || !Number.isInteger(accountCount) || accountCount < 0 || accountCount > 10) {
      return res.status(400).json({ accepted: false, error: 'Datos de confirmación EFRP inválidos.' });
    }
    if (applied && (!enabled || accountCount !== 1)) {
      return res.status(400).json({ accepted: false, error: 'La confirmación EFRP exige exactamente una cuenta habilitada.' });
    }
    const found = await pool.query(
      `SELECT id, android_id, enrollment_complete, device_owner_confirmed
       FROM devices WHERE id=$1 AND device_token=$2 LIMIT 1`,
      [deviceId, deviceToken]
    );
    const device = found.rows[0];
    if (!device) return res.status(401).json({ accepted: false, error: 'Dispositivo no autorizado.' });
    if (!device.enrollment_complete || !device.device_owner_confirmed ||
        !device.android_id || String(androidId).trim() !== String(device.android_id).trim()) {
      return res.status(403).json({ accepted: false, error: 'Identidad o administración del dispositivo no confirmada.' });
    }
    await audit(applied ? 'DEVICE_EFRP_POLICY_APPLIED' : 'DEVICE_EFRP_POLICY_FAILED', 'device', device.id,
      `enabled=${enabled}; accountCount=${accountCount}; androidConfirmed=${applied}; accountIdentifiers=omitted`);
    res.json({ accepted: true, applied });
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
    // Expired Factory Reset commands must not leave the device controls blocked forever.
    await pool.query(
      `UPDATE device_commands
       SET status='FAILED', completed_at=$1, result='FACTORY_RESET_AUTHORIZATION_EXPIRED_BEFORE_CONFIRMATION'
       WHERE action='AUTHORIZE_FACTORY_RESET'
         AND status IN ('SENT','PROCESSING')
         AND COALESCE((payload->>'expiresAt')::bigint, 0) <= $2`,
      [now(), Date.now()]
    );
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
      offline.token_id AS offline_unlock_token_id,
      offline.created_at AS offline_unlock_created_at,
      reset_auth.status AS factory_reset_auth_status,
      reset_auth.payload->>'expiresAt' AS factory_reset_authorization_expires_at
      FROM devices d
      LEFT JOIN LATERAL (
        SELECT id, action, status
        FROM device_commands
        WHERE device_id=d.id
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
        SELECT token, token_id, created_at
        FROM device_offline_unlocks
        WHERE device_id=d.id AND status='ISSUED'
        ORDER BY created_at DESC, id DESC LIMIT 1
      ) offline ON TRUE
      LEFT JOIN LATERAL (
        SELECT status, payload
        FROM device_commands
        WHERE device_id=d.id AND action='AUTHORIZE_FACTORY_RESET'
        ORDER BY created_at DESC, id DESC LIMIT 1
      ) reset_auth ON TRUE
      LEFT JOIN clients c ON c.id=ct.client_id
      ORDER BY enrollment.enrolled_at DESC NULLS LAST, d.updated_at DESC
    `);
    const offlineUnlockKeyReady = offlineUnlockKeyMatchesEmbedded();
    res.json(r.rows.map(({ config_password_salt, config_password_hash, ...device }) => ({
      ...device,
      offline_unlock_key_ready: offlineUnlockKeyReady,
      // Keep the same issued PIN visible while a remote UNLOCK is pending.
      // Android independently verifies that the latest executed command is this LOCK.
      // The signed JWT remains private to the device and is never exposed in the panel.
      offline_unlock_pin: offlineUnlockKeyReady && device.status === 'LOCKED' &&
        (!['SENT', 'PROCESSING'].includes(device.pending_command_status) ||
          device.pending_command_action === 'UNLOCK_DEVICE') &&
        device.offline_unlock_token_id
          ? deriveOfflineUnlockPin(device.id, device.offline_unlock_token_id)
          : null,
      config_password_configured: Boolean(config_password_hash && config_password_salt),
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

async function enqueueLatestDeviceCommand(deviceId, action) {
  const client = await pool.connect();
  try {
    await client.query('BEGIN');
    // Serialize lock/unlock replacement and ACK processing for this device.
    await client.query('SELECT pg_advisory_xact_lock(hashtext($1))', [String(deviceId)]);
    await client.query(
      `UPDATE device_commands
       SET status='SUPERSEDED', completed_at=$1, result='REPLACED_BY_NEWER_COMMAND'
       WHERE device_id=$2 AND action IN ('LOCK_DEVICE','UNLOCK_DEVICE')
         AND status IN ('SENT','PROCESSING')`,
      [now(), deviceId]
    );
    const versionResult = await client.query(
      'SELECT COALESCE(MAX(command_version),0)+1 AS next_version FROM device_commands WHERE device_id=$1',
      [deviceId]
    );
    const commandId = id();
    const commandVersion = Number(versionResult.rows[0].next_version);
    const createdAt = now();
    await client.query(
      "INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at,command_version) VALUES($1,$2,$3,'SENT',$4,$4,$5)",
      [commandId, deviceId, action, createdAt, commandVersion]
    );
    await client.query('COMMIT');
    return { commandId, commandVersion };
  } catch (error) {
    await client.query('ROLLBACK').catch(() => {});
    throw error;
  } finally {
    client.release();
  }
}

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
    if (!device.fcm_token) {
      const pendingCommand = await pool.query(
        `SELECT id FROM device_commands
         WHERE device_id=$1 AND status IN ('SENT','PROCESSING')
         LIMIT 1`,
        [device.id]
      );
      if (pendingCommand.rowCount) {
        return res.status(409).json({ error: 'Ya existe una orden pendiente; se requiere token FCM para sustituirla con una orden nueva.' });
      }
      return res.status(409).json({ error: 'El equipo todavía no ha registrado su token FCM. Abre la aplicación y sincroniza.' });
    }
    if (!firebaseMessaging) {
      return res.status(503).json({ error: 'Firebase Cloud Messaging no está configurado en el servidor.' });
    }

    const queued = await enqueueLatestDeviceCommand(device.id, 'LOCK_DEVICE');
    const { commandId, commandVersion } = queued;
    try {
      await firebaseMessaging.send({
        token: device.fcm_token,
        data: { commandId, commandVersion: String(commandVersion), deviceId: device.id, action: 'LOCK_DEVICE' },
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
      const pendingCommand = await pool.query(
        `SELECT id FROM device_commands
         WHERE device_id=$1 AND status IN ('SENT','PROCESSING')
         LIMIT 1`,
        [device.id]
      );
      if (pendingCommand.rowCount) {
        return res.status(409).json({ error: 'Ya existe una orden pendiente; se requiere token FCM para sustituirla con una orden nueva.' });
      }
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

    if (!firebaseMessaging) {
      return res.status(503).json({ error: 'Firebase Cloud Messaging no está configurado en el servidor.' });
    }

    const queued = await enqueueLatestDeviceCommand(device.id, 'UNLOCK_DEVICE');
    const { commandId, commandVersion } = queued;
    try {
      await firebaseMessaging.send({
        token: device.fcm_token,
        data: { commandId, commandVersion: String(commandVersion), deviceId: device.id, action: 'UNLOCK_DEVICE' },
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
  let client;
  let transactionOpen = false;
  try {
    client = await pool.connect();
    await client.query('BEGIN');
    transactionOpen = true;
    const found = await client.query(
      'SELECT id, android_id, fcm_token, enrollment_complete, device_owner_confirmed FROM devices WHERE id=$1 FOR UPDATE',
      [req.params.id]
    );
    const device = found.rows[0];
    if (!device) {
      await client.query('ROLLBACK'); transactionOpen = false; client.release(); client = null;
      return res.status(404).json({ error: 'Equipo no encontrado.' });
    }
    if (!device.enrollment_complete || !device.device_owner_confirmed) {
      await client.query('ROLLBACK'); transactionOpen = false; client.release(); client = null;
      return res.status(409).json({ error: 'Se requiere enrolamiento completo y Device Owner confirmado.' });
    }
    if (!device.fcm_token) {
      await client.query('ROLLBACK'); transactionOpen = false; client.release(); client = null;
      return res.status(409).json({ error: 'El equipo no tiene token FCM registrado.' });
    }
    if (!device.android_id) {
      await client.query('ROLLBACK'); transactionOpen = false; client.release(); client = null;
      return res.status(409).json({ error: 'Falta Android ID; no se puede vincular la autorización al equipo.' });
    }
    if (!firebaseMessaging) {
      await client.query('ROLLBACK'); transactionOpen = false; client.release(); client = null;
      return res.status(503).json({ error: 'Firebase Cloud Messaging no está configurado.' });
    }
    if (!factoryResetAuthKeyMatchesPublicKey()) {
      await client.query('ROLLBACK'); transactionOpen = false; client.release(); client = null;
      return res.status(503).json({ error: 'La clave privada RSA de restablecimiento no coincide con la clave pública integrada en Android o no está configurada.' });
    }
    await client.query(
      `UPDATE device_commands
       SET status='FAILED', completed_at=$2, result='FACTORY_RESET_AUTHORIZATION_EXPIRED_BEFORE_CONFIRMATION'
       WHERE device_id=$1 AND action='AUTHORIZE_FACTORY_RESET'
         AND status IN ('SENT','PROCESSING')
         AND COALESCE((payload->>'expiresAt')::bigint, 0) <= $3`,
      [device.id, now(), Date.now()]
    );
    const pending = await client.query(
      "SELECT id FROM device_commands WHERE device_id=$1 AND status IN ('SENT','PROCESSING') LIMIT 1",
      [device.id]
    );
    if (pending.rowCount) {
      await client.query('ROLLBACK'); transactionOpen = false; client.release(); client = null;
      return res.status(409).json({ error: 'Hay otra orden pendiente. Espera su confirmación antes de autorizar el restablecimiento.' });
    }
    const commandId = id();
    const signed = issueFactoryResetAuthorization(device.id, commandId, device.android_id);
    if (!signed) {
      await client.query('ROLLBACK'); transactionOpen = false; client.release(); client = null;
      return res.status(503).json({ error: 'No se pudo emitir la autorización firmada.' });
    }
    const payload = { authorization: signed.authorization, expiresAt: signed.payload.expiresAt };
    await client.query(
      "INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at,payload) VALUES($1,$2,'AUTHORIZE_FACTORY_RESET','SENT',$3,$3,$4::jsonb)",
      [commandId, device.id, now(), JSON.stringify(payload)]
    );
    const actor = req.adminClaims?.sub || req.adminClaims?.role || 'admin';
    await client.query(
      'INSERT INTO audit(id,action,entity,entity_id,details,created_at) VALUES($1,$2,$3,$4,$5,$6)',
      [id(), 'FACTORY_RESET_AUTHORIZATION_QUEUED', 'device', device.id,
        'admin=' + actor + '; commandId=' + commandId + '; expiresAt=' + new Date(signed.payload.expiresAt).toISOString(), now()]
    );
    await client.query('COMMIT');
    transactionOpen = false;
    client.release();
    client = null;

    try {
      await firebaseMessaging.send({
        token: device.fcm_token,
        data: { commandId, deviceId: device.id, action: 'AUTHORIZE_FACTORY_RESET' },
        android: { priority: 'high', ttl: 30 * 60 * 1000 }
      });
      await audit('FACTORY_RESET_AUTHORIZATION_SENT', 'device', device.id,
        'commandId=' + commandId + '; expiresAt=' + new Date(signed.payload.expiresAt).toISOString())
        .catch(error => console.error('FACTORY_RESET_AUTH_SENT_AUDIT_FAILED:', error.message));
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
  } catch (e) {
    if (client) {
      if (transactionOpen) await client.query('ROLLBACK').catch(() => {});
      client.release();
    }
    next(e);
  }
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

