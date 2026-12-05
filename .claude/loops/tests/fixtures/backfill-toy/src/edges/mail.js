'use strict';
// Network edge: the mail service. Tests replace this client; nothing else is faked.
async function send(payload) {
  const res = await fetch(process.env.MAIL_URL + '/messages', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error('mail_unavailable');
  return res.json();
}

module.exports = { send };
