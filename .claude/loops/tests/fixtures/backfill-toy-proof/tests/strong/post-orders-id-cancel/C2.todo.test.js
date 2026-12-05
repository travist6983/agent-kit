'use strict';
const { scenario, assert } = require('../../harness');

scenario.todo('C2: a cancel refunds the total that was charged', async (h) => {
  const order = await h.make.order({ subtotal_cents: 1000, tax_cents: 80, total_cents: 1080, charge_id: 'ch_7' });
  const res = await h.request('POST', '/orders/' + order.id + '/cancel');
  assert.equal(res.status, 200);
  assert.deepEqual(h.outbound('payment'), [{ method: 'refund', args: [{ charge_id: 'ch_7', amount_cents: 1080 }] }]);
});
