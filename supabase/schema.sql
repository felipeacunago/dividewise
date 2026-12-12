-- DivideWise schema for a new database. Run once in the Supabase SQL editor.
-- Existing databases are upgraded with the files in supabase/migrations instead.
-- Users are identified by the Google account email that IAP verifies; Supabase Auth is not used.
-- The backend talks to these tables with the secret key (which bypasses RLS).
-- RLS is enabled with no policies, so the publishable key cannot read or write anything.

create extension if not exists pgcrypto;

create table if not exists public.users (
  id uuid primary key default gen_random_uuid(),
  email text not null unique check (email = lower(email)),
  display_name text not null,
  created_at timestamptz not null default now()
);

create table if not exists public.groups (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) > 0),
  currency text not null default 'CLP', -- default for new expenses; each expense has its own
  created_by uuid references public.users (id) on delete set null,
  created_at timestamptz not null default now()
);

create table if not exists public.group_members (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups (id) on delete cascade,
  user_id uuid references public.users (id) on delete set null,
  email text check (email = lower(email)),
  display_name text not null check (length(trim(display_name)) > 0),
  created_at timestamptz not null default now(),
  unique (group_id, user_id)
);
create unique index if not exists group_members_group_email_uq
  on public.group_members (group_id, email) where email is not null;
create index if not exists group_members_user_idx on public.group_members (user_id);

create table if not exists public.expenses (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups (id) on delete cascade,
  description text not null check (length(trim(description)) > 0),
  amount numeric(14, 2) not null check (amount > 0),
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  paid_by uuid not null references public.group_members (id) on delete cascade,
  split_type text not null default 'equal'
    check (split_type in ('equal', 'exact', 'percent', 'shares')),
  category text,
  notes text,
  expense_date date not null default current_date,
  source text not null default 'web',
  created_by uuid references public.users (id) on delete set null,
  created_at timestamptz not null default now()
);
create index if not exists expenses_group_idx on public.expenses (group_id, expense_date desc);

create table if not exists public.expense_splits (
  expense_id uuid not null references public.expenses (id) on delete cascade,
  member_id uuid not null references public.group_members (id) on delete cascade,
  amount numeric(14, 2) not null check (amount >= 0),
  primary key (expense_id, member_id)
);
create index if not exists expense_splits_member_idx on public.expense_splits (member_id);

create table if not exists public.settlements (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups (id) on delete cascade,
  from_member uuid not null references public.group_members (id) on delete cascade,
  to_member uuid not null references public.group_members (id) on delete cascade,
  amount numeric(14, 2) not null check (amount > 0),
  currency text not null check (currency ~ '^[A-Z]{3}$'),
  settled_on date not null default current_date,
  notes text,
  created_by uuid references public.users (id) on delete set null,
  created_at timestamptz not null default now(),
  check (from_member <> to_member)
);
create index if not exists settlements_group_idx on public.settlements (group_id);

create table if not exists public.api_tokens (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.users (id) on delete cascade,
  name text not null,
  token_hash text not null unique,
  token_prefix text not null,
  created_at timestamptz not null default now(),
  last_used_at timestamptz,
  expires_at timestamptz -- null = never expires
);
alter table public.api_tokens add column if not exists expires_at timestamptz;
create index if not exists api_tokens_user_idx on public.api_tokens (user_id);

-- OAuth 2.1 for MCP clients (e.g. Claude connectors): dynamic client registration,
-- consent on the IAP-protected web app, short-lived access tokens and rotating refresh tokens.
-- Codes and tokens are stored as SHA-256 hashes.
create table if not exists public.oauth_clients (
  client_id text primary key,
  info jsonb not null,
  created_at timestamptz not null default now()
);

create table if not exists public.oauth_requests (
  id text primary key,
  client_id text not null references public.oauth_clients (client_id) on delete cascade,
  params jsonb not null,
  csrf text,
  user_id uuid references public.users (id) on delete cascade,
  expires_at timestamptz not null,
  created_at timestamptz not null default now()
);

create table if not exists public.oauth_codes (
  code_hash text primary key,
  client_id text not null references public.oauth_clients (client_id) on delete cascade,
  user_id uuid not null references public.users (id) on delete cascade,
  params jsonb not null,
  expires_at timestamptz not null
);

create table if not exists public.oauth_tokens (
  token_hash text primary key,
  kind text not null check (kind in ('access', 'refresh')),
  client_id text not null references public.oauth_clients (client_id) on delete cascade,
  user_id uuid not null references public.users (id) on delete cascade,
  scopes text[] not null default '{}',
  resource text,
  expires_at timestamptz not null,
  created_at timestamptz not null default now()
);
create index if not exists oauth_tokens_user_idx on public.oauth_tokens (user_id, client_id);

alter table public.users enable row level security;
alter table public.groups enable row level security;
alter table public.group_members enable row level security;
alter table public.expenses enable row level security;
alter table public.expense_splits enable row level security;
alter table public.settlements enable row level security;
alter table public.api_tokens enable row level security;
alter table public.oauth_clients enable row level security;
alter table public.oauth_requests enable row level security;
alter table public.oauth_codes enable row level security;
alter table public.oauth_tokens enable row level security;

-- Expenses and payments saved without a currency take their group's default.
create or replace function public.dw_default_currency() returns trigger
language plpgsql
set search_path = public
as $$
begin
  if new.currency is null then
    select g.currency into new.currency from groups g where g.id = new.group_id;
  end if;
  return new;
end;
$$;

create or replace trigger expenses_default_currency before insert on public.expenses
  for each row execute function public.dw_default_currency();
create or replace trigger settlements_default_currency before insert on public.settlements
  for each row execute function public.dw_default_currency();

-- Create or replace an expense together with its splits in one transaction.
-- p_currency null: the group's default for a new expense, unchanged for an existing one.
-- p_splits: [{"member_id": "...", "amount": 123.45}, ...]
create or replace function public.save_expense(
  p_expense_id uuid,
  p_group_id uuid,
  p_description text,
  p_amount numeric,
  p_paid_by uuid,
  p_split_type text,
  p_category text,
  p_notes text,
  p_expense_date date,
  p_source text,
  p_created_by uuid,
  p_splits jsonb,
  p_currency text default null
) returns uuid
language plpgsql
security definer
set search_path = public
as $$
declare
  v_id uuid;
begin
  if p_expense_id is null then
    insert into expenses (group_id, description, amount, currency, paid_by, split_type, category, notes,
                          expense_date, source, created_by)
    values (p_group_id, p_description, p_amount, p_currency, p_paid_by, p_split_type, p_category, p_notes,
            coalesce(p_expense_date, current_date), coalesce(p_source, 'web'), p_created_by)
    returning id into v_id;
  else
    update expenses
       set description = p_description, amount = p_amount,
           currency = coalesce(p_currency, currency), paid_by = p_paid_by,
           split_type = p_split_type, category = p_category, notes = p_notes,
           expense_date = coalesce(p_expense_date, expense_date)
     where id = p_expense_id and group_id = p_group_id
    returning id into v_id;
    if v_id is null then
      raise exception 'expense not found';
    end if;
    delete from expense_splits where expense_id = v_id;
  end if;

  insert into expense_splits (expense_id, member_id, amount)
  select v_id, (s ->> 'member_id')::uuid, (s ->> 'amount')::numeric
    from jsonb_array_elements(p_splits) s;

  return v_id;
end;
$$;

revoke all on function public.save_expense(uuid, uuid, text, numeric, uuid, text, text, text, date, text, uuid, jsonb, text)
  from public, anon, authenticated;
grant execute on function public.save_expense(uuid, uuid, text, numeric, uuid, text, text, text, date, text, uuid, jsonb, text)
  to service_role;

-- ---------------------------------------------------------------- search & reporting
-- Used by the MCP tools search_expenses and spending_summary. Filtering and totals run here so
-- the app never downloads whole expense histories. Every function takes the acting user's id and
-- only sees groups that user belongs to. Filters arrive as a jsonb object; absent keys mean "any":
--   group_ids [uuid], date_from / date_to (YYYY-MM-DD, inclusive), text, categories [text],
--   paid_by [member uuid], participants [member uuid], min_amount, max_amount, involving_me (bool)

create extension if not exists unaccent with schema extensions;
create extension if not exists pg_trgm with schema extensions;

-- Lowercase, accent-free text for matching ("Panadería" -> "panaderia"). Immutable so it can be indexed.
create or replace function public.dw_normalize(t text) returns text
language sql immutable parallel safe
as $$ select lower(extensions.unaccent('extensions.unaccent'::regdictionary, coalesce(t, ''))) $$;

create index if not exists expenses_search_trgm_idx on public.expenses
  using gin (public.dw_normalize(description || ' ' || coalesce(notes, '')) extensions.gin_trgm_ops);
create index if not exists expenses_group_category_idx on public.expenses (group_id, category);
create index if not exists expenses_paid_by_idx on public.expenses (paid_by);

create or replace function public.dw_filtered_expenses(p_user_id uuid, p_filters jsonb)
returns table (
  expense_id uuid, group_id uuid, group_name text, currency text, expense_date date, description text,
  category text, notes text, amount numeric, paid_by uuid, paid_by_name text, my_share numeric,
  i_paid boolean, created_at timestamptz
)
language sql stable security definer
set search_path = public, extensions
as $$
  with mine as (
    select m.id as member_id, m.group_id
      from group_members m
     where m.user_id = p_user_id
       and (p_filters -> 'group_ids' is null
            or m.group_id in (select jsonb_array_elements_text(p_filters -> 'group_ids')::uuid))
  ),
  needle as (
    -- escape LIKE wildcards in the user's text
    select replace(replace(replace(dw_normalize(p_filters ->> 'text'), '\', '\\'), '%', '\%'), '_', '\_') as t
  )
  select e.id, e.group_id, g.name, e.currency, e.expense_date, e.description, e.category, e.notes, e.amount,
         e.paid_by, pm.display_name, coalesce(ms.amount, 0), e.paid_by = mine.member_id, e.created_at
    from expenses e
    join mine on mine.group_id = e.group_id
    join groups g on g.id = e.group_id
    join group_members pm on pm.id = e.paid_by
    left join expense_splits ms on ms.expense_id = e.id and ms.member_id = mine.member_id
    cross join needle
   where (p_filters ->> 'date_from' is null or e.expense_date >= (p_filters ->> 'date_from')::date)
     and (p_filters ->> 'date_to' is null or e.expense_date <= (p_filters ->> 'date_to')::date)
     and (p_filters ->> 'text' is null
          or dw_normalize(e.description || ' ' || coalesce(e.notes, '')) like '%' || needle.t || '%')
     and (p_filters -> 'categories' is null
          or coalesce(e.category, 'otros') in (select jsonb_array_elements_text(p_filters -> 'categories')))
     and (p_filters -> 'paid_by' is null
          or e.paid_by in (select jsonb_array_elements_text(p_filters -> 'paid_by')::uuid))
     and (p_filters -> 'participants' is null
          or exists (select 1 from expense_splits s
                      where s.expense_id = e.id and s.amount > 0
                        and s.member_id in (select jsonb_array_elements_text(p_filters -> 'participants')::uuid)))
     and (p_filters ->> 'min_amount' is null or e.amount >= (p_filters ->> 'min_amount')::numeric)
     and (p_filters ->> 'max_amount' is null or e.amount <= (p_filters ->> 'max_amount')::numeric)
     and (coalesce((p_filters ->> 'involving_me')::boolean, false) = false
          or e.paid_by = mine.member_id or coalesce(ms.amount, 0) > 0)
$$;

create or replace function public.dw_search_expenses(
  p_user_id uuid, p_filters jsonb, p_sort text default 'date_desc', p_limit int default 20, p_offset int default 0
)
returns table (
  expense_id uuid, group_id uuid, group_name text, currency text, expense_date date, description text,
  category text, notes text, amount numeric, paid_by_name text, my_share numeric, i_paid boolean, total_count bigint
)
language sql stable security definer
set search_path = public, extensions
as $$
  select f.expense_id, f.group_id, f.group_name, f.currency, f.expense_date, f.description, f.category, f.notes,
         f.amount, f.paid_by_name, f.my_share, f.i_paid, count(*) over ()
    from dw_filtered_expenses(p_user_id, p_filters) f
   order by
     case when p_sort = 'amount_desc' then f.amount end desc nulls last,
     case when p_sort = 'amount_asc' then f.amount end asc nulls last,
     case when p_sort = 'date_asc' then f.expense_date end asc nulls last,
     f.expense_date desc, f.created_at desc
   limit least(greatest(coalesce(p_limit, 20), 1), 200)
  offset greatest(coalesce(p_offset, 0), 0)
$$;

create or replace function public.dw_spending_summary(p_user_id uuid, p_filters jsonb, p_group_by text default 'none')
returns table (
  bucket text, currency text, expense_count bigint, group_total numeric, my_share numeric, i_paid numeric
)
language sql stable security definer
set search_path = public, extensions
as $$
  select case p_group_by
           when 'day' then to_char(f.expense_date, 'YYYY-MM-DD')
           when 'week' then to_char(date_trunc('week', f.expense_date), 'YYYY-MM-DD')
           when 'month' then to_char(f.expense_date, 'YYYY-MM')
           when 'year' then to_char(f.expense_date, 'YYYY')
           when 'category' then coalesce(f.category, 'otros')
           when 'group' then f.group_name
           when 'payer' then f.paid_by_name
           else 'total'
         end,
         f.currency, count(*), sum(f.amount), sum(f.my_share), sum(case when f.i_paid then f.amount else 0 end)
    from dw_filtered_expenses(p_user_id, p_filters) f
   group by 1, 2
   order by 1, 2
$$;

revoke all on function public.dw_filtered_expenses(uuid, jsonb) from public, anon, authenticated;
revoke all on function public.dw_search_expenses(uuid, jsonb, text, int, int) from public, anon, authenticated;
revoke all on function public.dw_spending_summary(uuid, jsonb, text) from public, anon, authenticated;
grant execute on function public.dw_filtered_expenses(uuid, jsonb) to service_role;
grant execute on function public.dw_search_expenses(uuid, jsonb, text, int, int) to service_role;
grant execute on function public.dw_spending_summary(uuid, jsonb, text) to service_role;
