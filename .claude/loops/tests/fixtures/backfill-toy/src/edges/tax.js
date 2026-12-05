'use strict';
// Network edge: the tax service. Tests replace this client; nothing else is faked.
async function quote(payload) {
  const res = await fetch(process.env.TAX_URL + '/quotes', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error('tax_unavailable');
  return res.json();
}

module.exports = { quote };
