'use strict';
const { scenario, assert } = require('../../harness');

scenario('C1: no items is refused and nothing is stored or sent', async (h) => {
  const account = await h.make.account();
  for (const items of [[], undefined, 'pen']) {
    const res = await h.request('POST', '/orders', { body: { account_id: account.id, region: 'north', items } });
    assert.equal(res.status, 400);
    assert.deepEqual(res.body, { error: 'no_items' });
  }
  assert.deepEqual(await h.rows('SELECT id FROM orders'), []);
  assert.deepEqual(h.outbound(), []);
});
