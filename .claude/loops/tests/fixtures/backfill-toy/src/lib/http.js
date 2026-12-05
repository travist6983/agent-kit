'use strict';

function fail(status, code) {
  const err = new Error(code);
  err.status = status;
  err.code = code;
  return err;
}

function toId(raw) {
  const n = Number(raw);
  if (!Number.isInteger(n) || n < 1) throw fail(400, 'bad_id');
  return n;
}

module.exports = { fail, toId };
