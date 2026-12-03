-- Таблица profimet_tel_clicks. Сгенерировано gtm_tel_click_tag.py 2026-12-03. Скрипт этот SQL НЕ выполняет.
-- Колонки образца profimet_visits по схеме API (его индексы и политики API не отдаёт):
--   id bigint not null
--   created_at timestamp with time zone not null
--   rngst_client_id text not null
--   click_key text not null
--   gclid text
--   gbraid text
--   wbraid text
--   utm_source text
--   utm_medium text
--   utm_campaign text
--   utm_content text
--   page_url text
--   consent text
--   mark_source text
create table public.profimet_tel_clicks (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
  click_ts timestamptz not null,
  phone_norm text not null default '',
  phone_href text not null default '',
  rngst_client_id text not null default '',
  click_key text not null default '',
  gclid text not null default '',
  gbraid text not null default '',
  wbraid text not null default '',
  utm_source text not null default '',
  utm_medium text not null default '',
  utm_campaign text not null default '',
  utm_content text not null default '',
  page_url text not null default '',
  consent text not null default '',
  mark_source text not null default '',
  click_type text not null default '',
  device_class text not null default '',
  user_agent text not null default ''
);
-- повтор отсекается только при известном посетителе: без cookie rngst два разных человека в одну секунду не должны склеиваться
create unique index profimet_tel_clicks_uq on public.profimet_tel_clicks (rngst_client_id, click_ts, phone_norm) where rngst_client_id <> '';
create index profimet_tel_clicks_click_ts_idx on public.profimet_tel_clicks (click_ts);
create index profimet_tel_clicks_phone_idx on public.profimet_tel_clicks (phone_norm, click_ts);
create index profimet_tel_clicks_click_key_idx on public.profimet_tel_clicks (click_key) where click_key <> '';
alter table public.profimet_tel_clicks enable row level security;
create policy "anon insert" on public.profimet_tel_clicks for insert to anon with check (true);
-- чтение, изменение и удаление для anon НЕ открываются; читает скрипт с секретным ключом
