'use strict';
const { scenario, assert } = require('../../harness');

scenario('C4: a valid order is priced, answered and stored with its items', async (h) => {
  const account = await h.make.account();
  h.edge('tax', 'quote').returns({ tax_cents: 136 });
  h.edge('payment', 'charge').returns({ id: 'ch_42', status: 'succeeded' });
  const res = await h.request('POST', '/orders', {
    body: { account_id: account.id, region: 'south', items: [{ sku: 'pen', qty: 2, unit_cents: 250 }, { sku: 'ink', qty: 1, unit_cents: 1200 }] },
  });
  assert.equal(res.status, 201);
  assert.equal(typeof res.body.id, 'number');
  assert.deepEqual(res.body, { id: res.body.id, status: 'paid', subtotal_cents: 1700, discount_cents: 0, tax_cents: 136, total_cents: 1836 });
  assert.deepEqual(h.outbound('tax'), [{ method: 'quote', args: [{ region: 'south', amount_cents: 1700 }] }]);
  assert.deepEqual(
    await h.rows('SELECT customer_id, account_id, region, status, subtotal_cents, discount_cents, tax_cents, total_cents, charge_id FROM orders WHERE id = $1', [res.body.id]),
    [{ customer_id: account.customer_id, account_id: account.id, region: 'south', status: 'paid', subtotal_cents: 1700, discount_cents: 0, tax_cents: 136, total_cents: 1836, charge_id: 'ch_42' }]
  );
  assert.deepEqual(await h.rows('SELECT sku, qty, unit_cents FROM order_items WHERE order_id = $1 ORDER BY sku', [res.body.id]), [
    { sku: 'ink', qty: 1, unit_cents: 1200 },
    { sku: 'pen', qty: 2, unit_cents: 250 },
  ]);
});
