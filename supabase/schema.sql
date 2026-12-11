-- DivideWise schema. Run once in the Supabase SQL editor.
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
  currency text not null default 'CLP',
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

-- Create or replace an expense together with its splits in one transaction.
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
  p_splits jsonb
) returns uuid
language plpgsql
security definer
set search_path = public
as $$
declare
  v_id uuid;
begin
  if p_expense_id is null then
    insert into expenses (group_id, description, amount, paid_by, split_type, category, notes,
                          expense_date, source, created_by)
    values (p_group_id, p_description, p_amount, p_paid_by, p_split_type, p_category, p_notes,
            coalesce(p_expense_date, current_date), coalesce(p_source, 'web'), p_created_by)
    returning id into v_id;
  else
    update expenses
       set description = p_description, amount = p_amount, paid_by = p_paid_by,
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

revoke all on function public.save_expense(uuid, uuid, text, numeric, uuid, text, text, text, date, text, uuid, jsonb)
  from public, anon, authenticated;
grant execute on function public.save_expense(uuid, uuid, text, numeric, uuid, text, text, text, date, text, uuid, jsonb)
  to service_role;
