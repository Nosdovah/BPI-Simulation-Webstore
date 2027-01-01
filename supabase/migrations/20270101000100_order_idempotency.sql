-- Idempotensi checkout per (user_id, idempotency_key).
-- Non-destruktif: hanya menambah tabel baru; tidak menghapus/mengubah order lama.
create table if not exists public.osr_order_idempotency (
  user_id          text        not null,
  idempotency_key  text        not null,
  payload_hash     text        not null,
  order_ref        text        not null,
  order_payload    jsonb       not null,
  created_at_ms    bigint      not null,
  created_at       timestamptz not null default now(),
  primary key (user_id, idempotency_key)
);

comment on table public.osr_order_idempotency is
  'Kunci idempotensi checkout Webstore per user_id sesi server; unique (user_id, idempotency_key).';

create index if not exists osr_order_idempotency_order_ref_idx
  on public.osr_order_idempotency (order_ref);

alter table public.osr_order_idempotency enable row level security;
revoke all on table public.osr_order_idempotency from anon, authenticated;
grant all on table public.osr_order_idempotency to service_role;
