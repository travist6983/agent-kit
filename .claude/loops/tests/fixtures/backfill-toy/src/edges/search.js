'use strict';
// Network edge: the search service. Tests replace this client; nothing else is faked.
async function index(payload) {
  const res = await fetch(process.env.SEARCH_URL + '/documents', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error('search_unavailable');
  return res.json();
}

module.exports = { index };
