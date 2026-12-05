'use strict';
const { scenario, assert } = require('../../harness');

scenario('C5: the account is charged the total, and a declined charge stores nothing', async (h) => {
  const account = await h.make.account();
  const body = { account_id: account.id, region: 'north', items: [{ sku: 'pen', qty: 3, unit_cents: 400 }] };
  h.edge('tax', 'quote').returns({ tax_cents: 96 });
  const paid = await h.request('POST', '/orders', { body });
  assert.equal(paid.status, 201);
  assert.deepEqual(h.outbound('payment'), [{ method: 'charge', args: [{ account_id: account.id, amount_cents: 1296 }] }]);

  h.edge('payment', 'charge').returns({ id: 'ch_no', status: 'declined' });
  const declined = await h.request('POST', '/orders', { body });
  assert.equal(declined.status, 402);
  assert.deepEqual(declined.body, { error: 'payment_declined' });
  assert.deepEqual(await h.rows('SELECT id FROM orders WHERE id <> $1', [paid.body.id]), []);
  assert.equal(h.outbound('mail').length, 1);
});
