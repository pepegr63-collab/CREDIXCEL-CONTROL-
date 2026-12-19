import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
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

// Create an isolated test copy whose embedded offline-unlock fingerprint matches
// this ephemeral CI key. Production server.js keeps its real embedded fingerprint.
const testPublicDer = crypto.createPublicKey(privateKey).export({ type: 'spki', format: 'der' });
const testFingerprint = crypto.createHash('sha256').update(testPublicDer).digest('hex');
const productionServerPath = new URL('../server.js', import.meta.url);
testServerPath = new URL(`../.credixcel-offline-test-${deviceId}.mjs`, import.meta.url);
let testServerSource = await fs.readFile(productionServerPath, 'utf8');
const fingerprintMarker = /const OFFLINE_UNLOCK_EMBEDDED_PUBLIC_KEY_SHA256 = '[a-f0-9]+';/;
assert.match(testServerSource, fingerprintMarker, 'Expected the production offline-unlock fingerprint marker');
testServerSource = testServerSource.replace(
  fingerprintMarker,
  `const OFFLINE_UNLOCK_EMBEDDED_PUBLIC_KEY_SHA256 = '${testFingerprint}';`
);
await fs.writeFile(testServerPath, testServerSource, 'utf8');

const db = new Client({ connectionString: process.env.DATABASE_URL });
let server;
let testServerPath;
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
  server = spawn(process.execPath, [fileURLToPath(testServerPath)], {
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

  const configPassword = 'CorrectHorseBatteryStaple-42';
  const configPasswordSalt = crypto.randomBytes(16).toString('hex');
  const configPasswordHash = crypto.scryptSync(configPassword, configPasswordSalt, 64).toString('hex');
  await db.query(
    'INSERT INTO devices(id,enrollment_code,device_token,device_name,android_id,status,config_password_salt,config_password_hash) VALUES($1,$2,$3,$4,$5,$6,$7,$8)',
    [deviceId, `TEST-${deviceId}`, deviceToken, 'Offline unlock integration test', androidId, 'ACTIVE', configPasswordSalt, configPasswordHash]
  );

  async function verifyConfigPassword(value) {
    return fetch(`${baseUrl}/api/device/config/verify`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ deviceId, deviceToken, password: value })
    });
  }

  // Config-password verification is rate-limited persistently per device.
  const oversizedPassword = await verifyConfigPassword('x'.repeat(129));
  assert.equal(oversizedPassword.status, 400, 'Passwords longer than 128 characters must be rejected before scrypt');
  for (let attempt = 1; attempt <= 4; attempt++) {
    const rejected = await verifyConfigPassword('WrongPassword-' + attempt);
    assert.equal(rejected.status, 403, `Wrong config password attempt ${attempt} should be rejected`);
  }
  const fifthFailure = await verifyConfigPassword('WrongPassword-5');
  assert.equal(fifthFailure.status, 429, 'The fifth incorrect config-password attempt must trigger temporary lockout');
  const configThrottle = await db.query(
    'SELECT attempts, blocked_until FROM device_config_password_attempts WHERE device_id=$1',
    [deviceId]
  );
  assert.equal(Number(configThrottle.rows[0].attempts), 5);
  assert.ok(Number(configThrottle.rows[0].blocked_until) > Date.now(),
    'Config-password lockout must persist a future blocked_until timestamp');
  const correctDuringLockout = await verifyConfigPassword(configPassword);
  assert.equal(correctDuringLockout.status, 429, 'Correct password must not bypass an active lockout');

  // Simulate lockout expiry, then verify a valid password clears the failure state.
  await db.query(
    'UPDATE device_config_password_attempts SET attempts=5, window_started_at=$1, blocked_until=$2 WHERE device_id=$3',
    [Date.now() - 16 * 60 * 1000, Date.now() - 1, deviceId]
  );
  const postExpiryFailure = await verifyConfigPassword('WrongPassword-after-expiry');
  assert.equal(postExpiryFailure.status, 403, 'A new attempt should be accepted after the 15-minute window expires');
  const expiredThrottle = await db.query(
    'SELECT attempts, blocked_until FROM device_config_password_attempts WHERE device_id=$1',
    [deviceId]
  );
  assert.equal(Number(expiredThrottle.rows[0].attempts), 1,
    'Expired lockout must begin a fresh attempt window rather than preserving the old failure count');
  assert.equal(Number(expiredThrottle.rows[0].blocked_until), 0,
    'Expired lockout must be cleared when the next attempt is processed');
  const acceptedConfigPassword = await verifyConfigPassword(configPassword);
  assert.equal(acceptedConfigPassword.status, 200, 'The correct config password should be accepted after lockout expiry');
  const clearedConfigThrottle = await db.query(
    'SELECT attempts, blocked_until FROM device_config_password_attempts WHERE device_id=$1',
    [deviceId]
  );
  assert.equal(Number(clearedConfigThrottle.rows[0].attempts), 0,
    'Successful config-password verification must reset the attempt counter');
  assert.equal(Number(clearedConfigThrottle.rows[0].blocked_until), 0,
    'Successful config-password verification must clear the lockout');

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
    LANGUAGE plpgsql AS $body$
    BEGIN
      IF NEW.device_id = '${deviceId}' THEN
        RAISE EXCEPTION 'simulated offline token insert failure';
      END IF;
      RETURN NEW;
    END;
    $body$;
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


  // Exercise cryptographic rejection before a valid manual redemption.
  const currentAuthorization = await db.query(
    "SELECT id, token, status FROM device_offline_unlocks WHERE device_id=$1 AND lock_command_id=$2",
    [deviceId, newerLock]
  );
  assert.equal(currentAuthorization.rowCount, 1, 'Expected one authorization for the latest confirmed lock');
  assert.equal(currentAuthorization.rows[0].status, 'ISSUED');
  const currentToken = currentAuthorization.rows[0].token;
  const [encodedPayload, encodedSignature] = currentToken.split('.');
  const tamperedSignature = encodedSignature[0] === 'A'
    ? 'B' + encodedSignature.slice(1)
    : 'A' + encodedSignature.slice(1);
  const invalidSignatureResponse = await redeem(encodedPayload + '.' + tamperedSignature);
  assert.equal(invalidSignatureResponse.status, 401, 'A token with a modified RSA signature must be rejected');

  const tamperedPayload = Buffer.from(JSON.stringify({
    ...JSON.parse(Buffer.from(encodedPayload, 'base64url').toString('utf8')),
    deviceId: crypto.randomUUID()
  })).toString('base64url');
  const tamperedPayloadResponse = await redeem(tamperedPayload + '.' + encodedSignature);
  assert.equal(tamperedPayloadResponse.status, 401, 'A payload modified without a matching signature must be rejected');

  // Wrong Android IDs count toward the same persistent per-device throttle.
  await db.query(
    'DELETE FROM device_offline_unlock_attempts WHERE device_id=$1',
    [deviceId]
  );
  const mismatchAuditBefore = await db.query(
    "SELECT COUNT(*)::int AS count FROM audit WHERE entity_id=$1 AND action='DEVICE_OFFLINE_UNLOCK_ANDROID_ID_MISMATCH'",
    [deviceId]
  );
  const limitedAuditBefore = await db.query(
    "SELECT COUNT(*)::int AS count FROM audit WHERE entity_id=$1 AND action='DEVICE_OFFLINE_UNLOCK_RATE_LIMITED'",
    [deviceId]
  );
  for (let attempt = 1; attempt <= 5; attempt++) {
    const mismatch = await fetch(`${baseUrl}/api/device/offline-unlock/redeem`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ deviceId, deviceToken, token: currentToken, androidId: androidId + '-other' })
    });
    assert.equal(mismatch.status, 403, `Wrong Android ID attempt ${attempt} should be rejected and counted`);
  }
  const sixthMismatch = await fetch(`${baseUrl}/api/device/offline-unlock/redeem`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ deviceId, deviceToken, token: currentToken, androidId: androidId + '-other' })
  });
  assert.equal(sixthMismatch.status, 429, 'The sixth wrong Android ID attempt must trigger the persistent lockout');
  for (let retry = 0; retry < 8; retry++) {
    const blockedRetry = await fetch(`${baseUrl}/api/device/offline-unlock/redeem`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ deviceId, deviceToken, token: currentToken, androidId: androidId + '-other' })
    });
    assert.equal(blockedRetry.status, 429, 'Requests during lockout must remain blocked');
  }
  const mismatchThrottle = await db.query(
    'SELECT attempts, blocked_until FROM device_offline_unlock_attempts WHERE device_id=$1',
    [deviceId]
  );
  assert.equal(Number(mismatchThrottle.rows[0].attempts), 6,
    'Repeated blocked requests must not increase the attempt counter beyond the threshold');
  assert.ok(Number(mismatchThrottle.rows[0].blocked_until) > Date.now());
  const mismatchAuditAfter = await db.query(
    "SELECT COUNT(*)::int AS count FROM audit WHERE entity_id=$1 AND action='DEVICE_OFFLINE_UNLOCK_ANDROID_ID_MISMATCH'",
    [deviceId]
  );
  const limitedAuditAfter = await db.query(
    "SELECT COUNT(*)::int AS count FROM audit WHERE entity_id=$1 AND action='DEVICE_OFFLINE_UNLOCK_RATE_LIMITED'",
    [deviceId]
  );
  assert.equal(mismatchAuditAfter.rows[0].count - mismatchAuditBefore.rows[0].count, 5,
    'Only the five processed mismatched Android ID attempts should be audited');
  assert.equal(limitedAuditAfter.rows[0].count - limitedAuditBefore.rows[0].count, 1,
    'The transition into lockout must create exactly one audit row, regardless of blocked retries');
  const stillIssued = await db.query('SELECT status FROM device_offline_unlocks WHERE id=$1', [currentAuthorization.rows[0].id]);
  assert.equal(stillIssued.rows[0].status, 'ISSUED', 'Rejected identity/signature attempts must not consume the authorization');

  // Reset the test throttle window, then race two identical retries. Row locking must
  // serialize them: one consumes the token and the other receives the idempotent result.
  await db.query(
    'UPDATE device_offline_unlock_attempts SET attempts=0, window_started_at=$1, blocked_until=0 WHERE device_id=$2',
    [Date.now(), deviceId]
  );
  const concurrent = await Promise.all([redeem(currentToken), redeem(currentToken)]);
  const concurrentBodies = await Promise.all(concurrent.map(response => response.json()));
  assert.ok(concurrent.every(response => response.status === 200),
    'Concurrent same-device redemption requests should both resolve successfully');
  assert.equal(concurrentBodies.filter(body => body.idempotent === true).length, 1,
    'Exactly one concurrent request should be handled as an idempotent retry');
  const consumed = await db.query(
    'SELECT status, consumed_android_id FROM device_offline_unlocks WHERE id=$1',
    [currentAuthorization.rows[0].id]
  );
  assert.equal(consumed.rows[0].status, 'CONSUMED');
  assert.equal(consumed.rows[0].consumed_android_id, androidId);
  const confirmedAudits = await db.query(
    "SELECT id FROM audit WHERE entity_id=$1 AND action='DEVICE_OFFLINE_UNLOCK_CONFIRMED'",
    [deviceId]
  );
  assert.equal(confirmedAudits.rowCount, 1, 'Concurrent retries must create only one confirmation audit');
  const activeDevice = await db.query('SELECT status FROM devices WHERE id=$1', [deviceId]);
  assert.equal(activeDevice.rows[0].status, 'ACTIVE', 'A valid authorization with an ACTIVE contract must activate the device');

  // A later retry remains idempotent for the same enrolled Android ID.
  const repeated = await redeem(currentToken);
  const repeatedBody = await repeated.json();
  assert.equal(repeated.status, 200);
  assert.equal(repeatedBody.idempotent, true);

  // Six failures inside one 15-minute window must persistently block further attempts.
  await db.query(
    `INSERT INTO device_offline_unlock_attempts(device_id, attempts, window_started_at, blocked_until, updated_at)
     VALUES($1, 5, $2, 0, $3)
     ON CONFLICT(device_id) DO UPDATE SET attempts=5, window_started_at=$2, blocked_until=0, updated_at=$3`,
    [deviceId, Date.now(), new Date().toISOString()]
  );
  const limited = await redeem(currentToken);
  assert.equal(limited.status, 429, 'The sixth attempt in a window must be rate limited');
  const throttle = await db.query(
    'SELECT attempts, blocked_until FROM device_offline_unlock_attempts WHERE device_id=$1',
    [deviceId]
  );
  assert.equal(Number(throttle.rows[0].attempts), 6);
  assert.ok(Number(throttle.rows[0].blocked_until) > Date.now(),
    'Rate limit must persist a future blocked_until timestamp');

  // Clear the intentionally-triggered throttle so the following identity replay
  // assertion reaches Android ID binding rather than being masked by HTTP 429.
  await db.query(
    'UPDATE device_offline_unlock_attempts SET attempts=0, window_started_at=$1, blocked_until=0 WHERE device_id=$2',
    [Date.now(), deviceId]
  );

  // Consumed tokens cannot be replayed under a changed registered Android ID.
  await db.query('UPDATE devices SET android_id=$1 WHERE id=$2', [androidId + '-replacement', deviceId]);
  const replayOtherAndroid = await fetch(`${baseUrl}/api/device/offline-unlock/redeem`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ deviceId, deviceToken, token: currentToken, androidId: androidId + '-replacement' })
  });
  assert.equal(replayOtherAndroid.status, 401,
    'A consumed authorization signed for the original Android ID must be rejected after the registered Android ID changes');

  console.log('PASS: ACK rollback/retry and idempotency; no-contract issuance blocked; remote unlock/stale-cycle revocation; RSA signature and payload tampering rejected; Android ID binding enforced; concurrent redeem serialized; successful ACTIVE-contract redemption and idempotent retry; persistent offline-unlock throttling; persistent per-device config-password lockout, input bounds and successful reset.');
} finally {
  if (failpointInstalled && db._connected) {
    await db.query(`DROP TRIGGER IF EXISTS ${failTriggerName} ON device_offline_unlocks`).catch(() => {});
    await db.query(`DROP FUNCTION IF EXISTS ${failFunctionName}()`).catch(() => {});
  }
  if (server) {
    server.kill('SIGTERM');
    await new Promise(resolve => server.once('exit', resolve));
  }
  if (testServerPath) await fs.rm(testServerPath, { force: true }).catch(() => {});
  if (db._connected) {
    await db.query('DELETE FROM device_offline_unlocks WHERE device_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM device_offline_unlock_attempts WHERE device_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM device_config_password_attempts WHERE device_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM device_commands WHERE device_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM contracts WHERE device_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM audit WHERE entity_id=$1', [deviceId]).catch(() => {});
    await db.query('DELETE FROM devices WHERE id=$1', [deviceId]).catch(() => {});
    await db.end();
  }
}
