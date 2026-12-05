'use strict';
// Network edge: the payment service. Tests replace this client; nothing else is faked.
async function post(route, payload) {
  const res = await fetch(process.env.PAYMENT_URL + route, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error('payment_unavailable');
  return res.json();
}

module.exports = {
  charge: (payload) => post('/charges', payload),
  refund: (payload) => post('/refunds', payload),
};
