'use strict';
const { scenario, assert } = require('../../harness');

scenario('C2: an unknown account is refused', async (h) => {
  const res = await h.request('GET', '/accounts/999999999/balance');
  assert.equal(res.status, 404);
  assert.deepEqual(res.body, { error: 'account_not_found' });
});
