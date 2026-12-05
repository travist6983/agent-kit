'use strict';
const { scenario, assert } = require('../../harness');

scenario('C1: an account shows its balance and its available funds', async (h) => {
  const account = await h.make.account({ balance_cents: 1200, credit_cents: 300 });
  await h.make.account({ balance_cents: 7, credit_cents: 7 });
  const res = await h.request('GET', '/accounts/' + account.id + '/balance');
  assert.equal(res.status, 200);
  assert.deepEqual(res.body, { id: Number(account.id), balance_cents: 1200, available_cents: 1500 });
  const empty = await h.make.account();
  assert.deepEqual((await h.request('GET', '/accounts/' + empty.id + '/balance')).body, { id: Number(empty.id), balance_cents: 0, available_cents: 0 });
});
