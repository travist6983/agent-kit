'use strict';
const { scenario, assert } = require('../../harness');

scenario('C1: the health check answers ok', async (h) => {
  const res = await h.request('GET', '/health');
  assert.equal(res.status, 200);
  assert.deepEqual(res.body, { ok: true });
});
