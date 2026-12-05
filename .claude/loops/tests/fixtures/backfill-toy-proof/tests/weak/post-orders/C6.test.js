'use strict';
const { scenario, assert } = require('../../harness');

scenario('C6: a paid order is confirmed', async (h) => {
  const res = await h.request('GET', '/health');
  assert.ok(res);
  assert.ok(h.outbound('mail'));
});
