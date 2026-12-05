'use strict';
const { scenario, assert } = require('../../harness');

scenario('C3: an unknown or unpaid order is refused and left alone', async (h) => {
  const shipped = await h.make.order({ status: 'shipped' });
  const missing = await h.request('POST', '/orders/999999999/cancel');
  assert.equal(missing.status, 404);
  assert.deepEqual(missing.body, { error: 'order_not_found' });
  const unpaid = await h.request('POST', '/orders/' + shipped.id + '/cancel');
  assert.equal(unpaid.status, 409);
  assert.deepEqual(unpaid.body, { error: 'not_cancellable' });
  assert.deepEqual(await h.rows('SELECT status FROM orders WHERE id = $1', [shipped.id]), [{ status: 'shipped' }]);
  assert.deepEqual(h.outbound(), []);
});
