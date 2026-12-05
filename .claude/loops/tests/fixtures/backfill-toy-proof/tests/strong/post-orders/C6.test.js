'use strict';
const { scenario, assert } = require('../../harness');

scenario('C6: a paid order is confirmed by mail and sent to search', async (h) => {
  const customer = await h.make.customer({ email: 'buyer@example.test' });
  const account = await h.make.account({ customer_id: customer.id });
  const res = await h.request('POST', '/orders', { body: { account_id: account.id, region: 'east', items: [{ sku: 'pen', qty: 1, unit_cents: 100 }] } });
  assert.equal(res.status, 201);
  assert.deepEqual(h.outbound('mail'), [{ method: 'send', args: [{ to: 'buyer@example.test', template: 'order-confirmation', order_id: res.body.id }] }]);
  assert.deepEqual(h.outbound('search'), [{ method: 'index', args: [{ type: 'order', id: res.body.id, status: 'paid' }] }]);
});
