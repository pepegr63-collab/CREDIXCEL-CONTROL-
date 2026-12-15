import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { spawn } from 'node:child_process';
import pg from 'pg';

const { Client } = pg;
const port = 3217;
const baseUrl = `http://127.0.0.1:${port}`;
const deviceId = crypto.randomUUID();
const deviceToken = crypto.randomBytes(32).toString('hex');
const androidId = `android-${crypto.randomBytes(8).toString('hex')}`;
const { privateKey } = crypto.generateKeyPairSync('rsa', {
  modulusLength: 2048,
  privateKeyEncoding: { type: 'pkcs8', format: 'pem' },
  publicKeyEncoding: { type: 'spki', format: 'pem' }
});

const db = new Client({ connectionString: process.env.DATABASE_URL });
let server;
let commandSequence = 0;
const failTriggerName = `test_offline_unlock_fail_${deviceId.replace(/-/g, '')}`;
const failFunctionName = `test_offline_unlock_fail_fn_${deviceId.replace(/-/g, '')}`;
let failpointInstalled = false;

async function waitForServer() {
  for (let i = 0; i < 40; i++) {
    try {
      const response = await fetch(`${baseUrl}/health`);
      if (response.ok) return;
    } catch {}
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  throw new Error('Server did not become healthy in time.');
}

async function createCommand(action) {
  const commandId = crypto.randomUUID();
  commandSequence += 1;
  const createdAt = new Date(Date.now() + commandSequence * 1000).toISOString();
  await db.query(
    "INSERT INTO device_commands(id,device_id,action,status,created_at,sent_at) VALUES($1,$2,$3,'PROCESSING',$4,$4)",
    [commandId, deviceId, action, createdAt]
  );
  return commandId;
}

async function acknowledge(commandId, expectedStatus = 200) {
  const response = await fetch(`${baseUrl}/api/device/commands/ack`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ deviceId, deviceToken, commandId, success: true, result: 'integration-test-ok' })
  });
  const body = await response.json();
  assert.equal(response.status, expectedStatus, JSON.stringify(body));
  return body;
}

async function redeem(token) {
  return fetch(`${baseUrl}/api/device/offline-unlock/redeem`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ deviceId, deviceToken, token, androidId })
  });
}

try {
  assert.ok(process.env.DATABASE_URL, 'DATABASE_URL is required');
  await db.connect();
  server = spawn(process.execPath, ['server.js'], {
    env: {
      ...process.env,
      PORT: String(port),
      OFFLINE_UNLOCK_PRIVATE_KEY_PEM: privateKey,
      ADMIN_SECRET: process.env.ADMIN_SECRET || 'ci-offline-test-secret',
      ADMIN_PASSWORD: process.env.ADMIN_PASSWORD || 'ci-offline-test-password'
    },
    stdio: 'inherit'
  });
  await waitForServer();

  await db.query(
    'INSERT INTO devices(id,enrollment_code,device_token,device_name,android_id,status) VALUES($1,$2,$3,$4,$5,$6)',
    [deviceId, `TEST-${deviceId}`, deviceToken, 'Offline unlock integration test', androidId, 'ACTIVE']
  );

  // A confirmed lock without an ACTIVE contract must never produce an offline token.
  const lockWithoutContract = await createCommand('LOCK_DEVICE');
  await acknowledge(lockWithoutContract);
  const absent = await db.query(
    "SELECT id FROM device_offline_unlocks WHERE device_id=$1 AND lock_command_id=$2",
    [deviceId, lockWithoutContract]
  );
  assert.equal(absent.rowCount, 0, 'No token should be issued without an ACTIVE contract');

  await db.query(
    "INSERT INTO contracts(id,client_id,device_id,status,created_at) VALUES($1,$2,$3,'ACTIVE',$4)",
    [crypto.randomUUID(), crypto.randomUUID(), deviceId, new Date().toISOString()]
  );
  await db.query("UPDATE devices SET status='ACTIVE' WHERE id=$1", [deviceId]);

  // Force a failure in the middle of lock finalization. The command, device state,
  // token issuance, and audit must all roll back together, leaving ACK retryable.
  const lockWithContract = await createCommand('LOCK_DEVICE');
  await db.query(`
    CREATE FUNCTION ${failFunctionName}() RETURNS trigger
    LANGUAGE plpgsql AS $
    BEGIN
      IF NEW.device_id = '${deviceId}' THEN
        RAISE EXCEPTION 'simulated offline token insert failure';
      END IF;
      RETURN NEW;
    END;
    $;
  `);
  await db.query(`
    CREATE TRIGGER ${failTriggerName}
    BEFORE INSERT ON device_offline_unlocks
    FOR EACH ROW EXECUTE FUNCTION ${failFunctionName}()
  `);
  failpointInstalled = true;

  await acknowledge(lockWithContract, 500);
  const rolledBackCommand = await db.query(
    'SELECT status FROM device_commands WHERE id=$1', [lockWithContract]
  );
  const rolledBackDevice = await db.query(
    'SELECT status FROM devices WHERE id=$1', [deviceId]
  );
  const rolledBackToken = await db.query(
    'SELECT id FROM device_offline_unlocks WHERE device_id=$1 AND lock_command_id=$2',
    [deviceId, lockWithContract]
  );
  assert.equal(rolledBackCommand.rows[0].status, 'PROCESSING',
    'A failed transaction must leave the command retryable');
  assert.equal(rolledBackDevice.rows[0].status, 'ACTIVE',
    'A failed lock transaction must not commit the device state');
  assert.equal(rolledBackToken.rowCount, 0,
    'A failed lock transaction must not leave a partial offline token');

  await db.query(`DROP TRIGGER ${failTriggerName} ON device_offline_unlocks`);
  await db.query(`DROP FUNCTION ${failFunctionName}()`);
  failpointInstalled = false;

  // Retry after the transient failure must complete all side effects exactly once.
  await acknowledge(lockWithContract);
  const duplicateAck = await acknowledge(lockWithContract);
  assert.equal(duplicateAck.idempotent, true, 'A repeated ACK after commit must be idempotent');
  const issued = await db.query(
    "SELECT id, token, status FROM device_offline_unlocks WHERE device_id=$1 AND lock_command_id=$2",
    [deviceId, lockWithContract]
  );
  assert.equal(issued.rowCount, 1, 'Expected exactly one offline authorization after retry');
  assert.equal(issued.rows[0].status, 'ISSUED');
  const lockState = await db.query('SELECT status FROM devices WHERE id=$1', [deviceId]);
  assert.equal(lockState.rows[0].status, 'LOCKED');
  const oldToken = issued.rows[0].token;

  // A confirmed remote unlock revokes every outstanding authorization.
  const remoteUnlock = await createCommand('UNLOCK_DEVICE');
  await acknowledge(remoteUnlock);
  const revokedAfterRemoteUnlock = await db.query(
    'SELECT status FROM device_offline_unlocks WHERE id=$1',
    [issued.rows[0].id]
  );
  assert.equal(revokedAfterRemoteUnlock.rows[0].status, 'REVOKED');
  const remoteRedeem = await redeem(oldToken);
  assert.equal(remoteRedeem.status, 409, 'A token from a remotely unlocked lock cycle must be rejected');

  // A later lock supersedes tokens from earlier lock cycles even if a stale row is reactivated.
  await db.query("UPDATE devices SET status='ACTIVE' WHERE id=$1", [deviceId]);
  const newerLock = await createCommand('LOCK_DEVICE');
  await acknowledge(newerLock);
  await db.query("UPDATE device_offline_unlocks SET status='ISSUED' WHERE id=$1", [issued.rows[0].id]);
  const staleRedeem = await redeem(oldToken);
  assert.equal(staleRedeem.status, 409, 'A token tied to an older lock command must be rejected');
  const staleRow = await db.query('SELECT status FROM device_offline_unlocks WHERE id=$1', [issued.rows[0].id]);
  assert.equal(staleRow.rows[0].status, 'REVOKED');

  console.log('PASS: ACK transaction rolls back on mid-flight failure; retry completes once; duplicate ACK is idempotent; no-contract issuance blocked; remote unlock revokes tokens; stale lock-cycle tokens rejected.');
} finally {
  if (failpointInstalled && db._connected) {
    await db.query(`DROP TRIGGER IF EXISTS ${'${failTriggerName}'} ON device_offline_unlocks`).catch(() => {});
    await db.query(`DROP FUNCTION IF EXISTS ${'${failFunctionName}'}()`).catch(() => {});
  }
  if (server) {
    server.kill('SIGTERM');
    await new Promise(resolve => server.once('exit', resolve));
  }
  if (db._connected) {
    await db.query('DELETE FROM device_offline_unlocks WHERE device_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM device_offline_unlock_attempts WHERE device_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM device_commands WHERE device_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM contracts WHERE device_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM audit WHERE entity_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM devices WHERE id=$1', [deviceId]).catch(() => {});
    await db.end();
  }
}
