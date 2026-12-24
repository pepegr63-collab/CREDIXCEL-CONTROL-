import test from 'node:test';
import assert from 'node:assert/strict';
import { createEfrpConfigHandler } from '../efrp-config.js';

const validBody = { deviceId: 'device-1', deviceToken: 'token-1', androidId: '123456789012345' };
const validDevice = {
  id: 'device-1',
  android_id: '123456789012345',
  enrollment_complete: true,
  device_owner_confirmed: true
};

function setup({ device = validDevice, env = '1234567890, 9876543210' } = {}) {
  const previousEnv = process.env.EFRP_ALLOWED_ACCOUNT_IDS;
  if (env === null) delete process.env.EFRP_ALLOWED_ACCOUNT_IDS;
  else process.env.EFRP_ALLOWED_ACCOUNT_IDS = env;
  const calls = { query: [], audit: [] };
  const pool = { query: async (...args) => {
    calls.query.push(args);
    return { rows: device ? [device] : [] };
  }};
  const audit = async (...args) => calls.audit.push(args);
  const handler = createEfrpConfigHandler({ pool, audit });
  const response = {
    statusCode: 200, headers: {}, body: undefined,
    set(name, value) { this.headers[name.toLowerCase()] = value; return this; },
    status(code) { this.statusCode = code; return this; },
    json(value) { this.body = value; return this; }
  };
  return {
    calls, response, handler,
    restore() {
      if (previousEnv === undefined) delete process.env.EFRP_ALLOWED_ACCOUNT_IDS;
      else process.env.EFRP_ALLOWED_ACCOUNT_IDS = previousEnv;
    }
  };
}

async function invoke(options = {}, body = validBody) {
  const state = setup(options);
  let forwardedError;
  try {
    await state.handler({ body }, state.response, error => { forwardedError = error; });
    assert.equal(state.response.headers['cache-control'], 'no-store');
    assert.equal(forwardedError, undefined);
    return state;
  } finally {
    state.restore();
  }
}

test('400: rechaza credenciales incompletas antes de consultar la base', async () => {
  const s = await invoke({}, { deviceId: 'device-1' });
  assert.equal(s.response.statusCode, 400);
  assert.equal(s.calls.query.length, 0);
});

test('401: rechaza token o dispositivo no reconocido', async () => {
  const s = await invoke({ device: null });
  assert.equal(s.response.statusCode, 401);
  assert.equal(s.calls.audit.length, 0);
});

test('409: exige enrolamiento completo y Device Owner confirmado', async () => {
  const s = await invoke({ device: { ...validDevice, device_owner_confirmed: false } });
  assert.equal(s.response.statusCode, 409);
  assert.equal(s.calls.audit.length, 0);
});

test('403: rechaza androidId diferente', async () => {
  const s = await invoke({}, { ...validBody, androidId: '999999999999999' });
  assert.equal(s.response.statusCode, 403);
  assert.equal(s.calls.audit.length, 0);
});

test('503: devuelve configuración vacía sin filtrar cuentas', async () => {
  const s = await invoke({ env: null });
  assert.equal(s.response.statusCode, 503);
  assert.deepEqual(s.response.body.accounts, []);
  assert.equal(s.response.body.configured, false);
});

test('503: rechaza identificadores mal formados y más de diez cuentas', async () => {
  const malformed = await invoke({ env: '12345,not-an-id' });
  assert.equal(malformed.response.statusCode, 503);
  const tooMany = await invoke({ env: Array.from({ length: 11 }, (_, i) => String(1000000000 + i)).join(',') });
  assert.equal(tooMany.response.statusCode, 503);
});

test('200: entrega cuentas válidas sin duplicados y audita sin registrar identificadores', async () => {
  const s = await invoke({ env: '1234567890, 9876543210,1234567890' });
  assert.equal(s.response.statusCode, 200);
  assert.deepEqual(s.response.body, {
    configured: true, enabled: true, accounts: ['1234567890', '9876543210']
  });
  assert.equal(s.calls.audit.length, 1);
  assert.equal(s.calls.audit[0][0], 'DEVICE_EFRP_CONFIG_DELIVERED');
  assert.equal(s.calls.audit[0][3].includes('1234567890'), false);
});
