'use strict';
const { scenario, assert } = require('../../harness');

scenario('C3: an id that is not a whole number of at least 1 is refused', async (h) => {
  const METHOD = 'GET', PREFIX = '/customers/', SUFFIX = '/orders';
  for (const id of ["abc", "0", "-3", "1.5"]) {
    const res = await h.request(METHOD, PREFIX + id + SUFFIX);
    assert.equal(res.status, 400);
    assert.deepEqual(res.body, { error: "bad_id" });
  }
  assert.deepEqual(h.outbound(), []);
  const one = await h.request(METHOD, PREFIX + '1' + SUFFIX);
  assert.equal(one.status, 200);
  assert.deepEqual(one.body, { orders: [] });
});
