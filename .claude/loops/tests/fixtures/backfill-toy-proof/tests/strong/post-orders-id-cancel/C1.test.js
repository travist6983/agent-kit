'use strict';
const { scenario, assert } = require('../../harness');

scenario('C1: a paid order is cancelled, stored as cancelled, and the customer is told', async (h) => {
  const customer = await h.make.customer({ email: 'buyer@example.test' });
  const order = await h.make.order({ customer_id: customer.id });
  const other = await h.make.order();
  const res = await h.request('POST', '/orders/' + order.id + '/cancel');
  assert.equal(res.status, 200);
  assert.deepEqual(res.body, { id: Number(order.id), status: 'cancelled' });
  assert.deepEqual(await h.rows('SELECT id, status FROM orders ORDER BY id'), [
    { id: order.id, status: 'cancelled' },
    { id: other.id, status: 'paid' },
  ]);
  assert.deepEqual(h.outbound('mail'), [{ method: 'send', args: [{ to: 'buyer@example.test', template: 'order-cancelled', order_id: Number(order.id) }] }]);
});
