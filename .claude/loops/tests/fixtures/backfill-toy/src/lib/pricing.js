'use strict';

const DISCOUNT_FLOOR_CENTS = 10000;
const DISCOUNT_RATE = 0.1;

function subtotal(items) {
  let sum = 0;
  for (const item of items) sum += item.qty * item.unit_cents;
  return sum;
}

// Orders of 100.00 or more get ten percent off.
function discount(subtotalCents) {
  if (subtotalCents > DISCOUNT_FLOOR_CENTS) {
    return Math.round(subtotalCents * DISCOUNT_RATE);
  }
  return 0;
}

function price(items, taxCents) {
  const sub = subtotal(items);
  const off = discount(sub);
  return { subtotal_cents: sub, discount_cents: off, tax_cents: taxCents, total_cents: sub - off + taxCents };
}

module.exports = { subtotal, discount, price };
