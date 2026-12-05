'use strict';
const { scenario, assert } = require('../../harness');

scenario('C1: orders are listed newest first with id, status and total', async (h) => {
  const customer = await h.make.customer();
  const old = await h.make.order({ customer_id: customer.id, total_cents: 100, created_at: '2024-01-01T00:00:00Z' });
  const mid = await h.make.order({ customer_id: customer.id, total_cents: 200, created_at: '2024-02-01T00:00:00Z' });
  const twin = await h.make.order({ customer_id: customer.id, total_cents: 300, created_at: '2024-02-01T00:00:00Z' });
  await h.make.order({ total_cents: 999 });
  const res = await h.request('GET', '/customers/' + customer.id + '/orders');
  assert.equal(res.status, 200);
  assert.deepEqual(res.body, {
    orders: [
      { id: Number(twin.id), status: 'paid', total_cents: 300 },
      { id: Number(mid.id), status: 'paid', total_cents: 200 },
      { id: Number(old.id), status: 'paid', total_cents: 100 },
    ],
  });
  const nobody = await h.make.customer();
  assert.deepEqual((await h.request('GET', '/customers/' + nobody.id + '/orders')).body, { orders: [] });
});
