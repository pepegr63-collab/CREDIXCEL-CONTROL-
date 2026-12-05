import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import pg from 'pg';

const { Client } = pg;
const port = Number(process.env.TEST_PORT || 3188);
const baseUrl = `http://127.0.0.1:${port}`;
const databaseUrl = process.env.DATABASE_URL;
const adminSecret = process.env.ADMIN_SECRET;
const adminPassword = process.env.ADMIN_PASSWORD;
if (!databaseUrl || !adminSecret || !adminPassword) {
  throw new Error('DATABASE_URL, ADMIN_SECRET and ADMIN_PASSWORD are required');
}

const server = spawn(process.execPath, ['server.js'], {
  env: { ...process.env, PORT: String(port) },
  stdio: ['ignore', 'pipe', 'pipe']
});
let serverOutput = '';
server.stdout.on('data', chunk => { serverOutput += chunk.toString(); });
server.stderr.on('data', chunk => { serverOutput += chunk.toString(); });

async function waitForServer() {
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    if (server.exitCode !== null) throw new Error(`Server exited early:\n${serverOutput}`);
    try {
      const response = await fetch(`${baseUrl}/health`);
      if (response.ok) return;
    } catch {}
    await new Promise(resolve => setTimeout(resolve, 400));
  }
  throw new Error(`Server did not become healthy:\n${serverOutput}`);
}

async function json(path, options = {}) {
  const response = await fetch(`${baseUrl}${path}`, {
    ...options,
    headers: { 'content-type': 'application/json', ...(options.headers || {}) }
  });
  const body = await response.json();
  return { status: response.status, body };
}

const db = new Client({ connectionString: databaseUrl });
let failures = 0;
try {
  await db.connect();
  await waitForServer();

  const unauthorized = await json('/api/admin/lock-message');
  assert.equal(unauthorized.status, 401, 'admin endpoint must reject requests without JWT');

  const login = await json('/api/admin/login', {
    method: 'POST',
    body: JSON.stringify({ username: 'admin', password: adminPassword })
  });
  assert.equal(login.status, 200, 'admin login should succeed');
  assert.ok(login.body.token, 'login should return JWT');
  const auth = { authorization: `Bearer ${login.body.token}` };

  const defaults = await json('/api/admin/lock-message', { headers: auth });
  assert.equal(defaults.status, 200);
  assert.deepEqual(defaults.body, {
    screenTitle: 'CREDIXCEL CONTROL',
    title: 'CREDIXCEL CONTROL DISPOSITIVO ADMINISTRADO',
    body: 'Este equipo tiene una restricción administrativa de CREDIXCEL.',
    instructions: 'La liberación requiere una orden UNLOCK_DEVICE autenticada desde el panel.'
  }, 'fresh database should return the documented default message');

  const invalid = await json('/api/admin/lock-message', {
    method: 'PUT', headers: auth,
    body: JSON.stringify({ screenTitle: 'CREDIXCEL CONTROL', title: '', body: 'Mensaje', instructions: 'Instrucciones' })
  });
  assert.equal(invalid.status, 400, 'empty fields must be rejected');

  const tooLong = await json('/api/admin/lock-message', {
    method: 'PUT', headers: auth,
    body: JSON.stringify({ screenTitle: 'CREDIXCEL CONTROL', title: 'T'.repeat(121), body: 'Mensaje', instructions: 'Instrucciones' })
  });
  assert.equal(tooLong.status, 400, 'title length limit must be enforced');

  const customMessage = {
    screenTitle: 'ENCABEZADO EDITABLE DE PRUEBA',
    title: 'AVISO DE PRUEBA',
    body: 'Mensaje temporal de integración.',
    instructions: 'No ejecutar acciones de bloqueo ni liberación.'
  };
  const saved = await json('/api/admin/lock-message', {
    method: 'PUT', headers: auth, body: JSON.stringify(customMessage)
  });
  assert.equal(saved.status, 200);
  assert.equal(saved.body.saved, true);
  assert.deepEqual(saved.body.message, customMessage);
  assert.deepEqual(saved.body.notifications,
    { configured: false, targeted: 0, sent: 0, failed: 0 },
    'without Firebase credentials, the API must report FCM as not configured');

  const reloaded = await json('/api/admin/lock-message', { headers: auth });
  assert.deepEqual(reloaded.body, customMessage, 'message must persist in PostgreSQL');

  const deviceId = 'ci-lock-message-device';
  const deviceToken = 'ci-device-auth-token';
  await db.query(
    `INSERT INTO devices(id,enrollment_code,device_token,device_name,status,updated_at)
     VALUES($1,$2,$3,$4,'ACTIVE',NOW()::text)`,
    [deviceId, 'CI-ONLY-CODE', deviceToken, 'CI synthetic device']
  );
  const sync = await json('/api/device/sync', {
    method: 'POST',
    body: JSON.stringify({ deviceId, deviceToken })
  });
  assert.equal(sync.status, 200);
  assert.equal(sync.body.status, 'ACTIVE');
  assert.deepEqual(sync.body.lockMessage, customMessage,
    'device sync must return the latest global message');
  assert.equal(sync.body.lockMessageText,
    [customMessage.screenTitle, customMessage.title, customMessage.body, customMessage.instructions].join('\n'),
    'lockMessageText must contain real line breaks, not literal backslash-n characters');

  const state = await db.query('SELECT status FROM devices WHERE id=$1', [deviceId]);
  assert.equal(state.rows[0].status, 'ACTIVE',
    'updating global message must not change device lock state');
  const commands = await db.query('SELECT COUNT(*)::int AS count FROM device_commands WHERE device_id=$1', [deviceId]);
  assert.equal(commands.rows[0].count, 0,
    'global message update must not create LOCK_DEVICE or UNLOCK_DEVICE commands');

  await db.query(
    `INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at)
     VALUES('ci-pending-lock', $1, 'LOCK_DEVICE', 'SENT', NOW()::text, NOW()::text)`,
    [deviceId]
  );
  const pendingList = await json('/api/admin/devices', { headers: auth });
  assert.equal(pendingList.status, 200);
  const pendingDevice = pendingList.body.find(device => device.id === deviceId);
  assert.equal(pendingDevice.pending_command_action, 'LOCK_DEVICE',
    'panel device list must expose a lock command that is waiting for the device');
  assert.equal(pendingDevice.pending_command_status, 'SENT',
    'panel must distinguish sent-but-unconfirmed from a confirmed lock');
  const duplicateLock = await json(`/api/admin/devices/${deviceId}/lock`, {
    method: 'POST', headers: auth, body: '{}'
  });
  assert.equal(duplicateLock.status, 409,
    'server must reject duplicate lock commands while an offline command is pending');
  assert.match(duplicateLock.body.error, /orden.*pendiente/i);

  await db.query(
    "UPDATE device_commands SET status='EXECUTED' WHERE id='ci-pending-lock'"
  );
  await db.query("UPDATE devices SET status='LOCKED' WHERE id=$1", [deviceId]);
  await db.query(
    `INSERT INTO clients(id,name,created_at) VALUES('ci-lock-client','CI lock client',NOW()::text)`
  );
  await db.query(
    `INSERT INTO contracts(id,client_id,device_id,status,created_at)
     VALUES('ci-lock-contract','ci-lock-client',$1,'ACTIVE',NOW()::text)`,
    [deviceId]
  );
  const confirmedList = await json('/api/admin/devices', { headers: auth });
  const confirmedDevice = confirmedList.body.find(device => device.id === deviceId);
  assert.equal(confirmedDevice.unlock_ready, true,
    'panel must enable unlock only after a confirmed lock and ACTIVE contract');

  await db.query(
    `INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at)
     VALUES('ci-pending-unlock', $1, 'UNLOCK_DEVICE', 'SENT', NOW()::text, NOW()::text)`,
    [deviceId]
  );
  const pendingUnlockList = await json('/api/admin/devices', { headers: auth });
  const pendingUnlockDevice = pendingUnlockList.body.find(device => device.id === deviceId);
  assert.equal(pendingUnlockDevice.pending_command_action, 'UNLOCK_DEVICE',
    'panel device list must expose a pending unlock so it can disable duplicate requests');

  const reset = await json('/api/admin/lock-message/reset', {
    method: 'POST', headers: auth, body: '{}'
  });
  assert.equal(reset.status, 200);
  assert.equal(reset.body.saved, true);
  assert.deepEqual(reset.body.message, defaults.body,
    'reset must restore documented defaults');
  const afterReset = await json('/api/admin/lock-message', { headers: auth });
  assert.deepEqual(afterReset.body, defaults.body, 'reset must persist defaults');

  const finalState = await db.query('SELECT status FROM devices WHERE id=$1', [deviceId]);
  assert.equal(finalState.rows[0].status, 'LOCKED',
    'reset must not change the previously confirmed device lock state');
  console.log('PASS: PostgreSQL initialization, admin auth, defaults, validation, save/read persistence, device sync, no lock/unlock side effects, and reset.');
} catch (error) {
  failures++;
  console.error(error);
  console.error(serverOutput);
} finally {
  await db.end().catch(() => {});
  server.kill('SIGTERM');
  await new Promise(resolve => {
    if (server.exitCode !== null) return resolve();
    const timer = setTimeout(resolve, 3000);
    server.once('exit', () => { clearTimeout(timer); resolve(); });
  });
}
if (failures) process.exit(1);
