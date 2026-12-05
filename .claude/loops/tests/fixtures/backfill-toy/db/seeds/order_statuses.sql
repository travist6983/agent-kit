-- Lookup table. On the allowlist in backfill.config.json.
INSERT INTO public.order_statuses (code, label, is_open) VALUES
  ('paid', 'Paid', true),
  ('shipped', 'Shipped', false),
  ('cancelled', 'Cancelled', false);
