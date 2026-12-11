-- DivideWise schema. Run once in the Supabase SQL editor.
-- The backend talks to these tables with the secret key (which bypasses RLS).
-- RLS is enabled with no policies, so the publishable key cannot read or write anything.

create extension if not exists pgcrypto;

create table if not exists public.profiles (
  id uuid primary key references auth.users (id) on delete cascade,
  email text,
  display_name text not null,
  created_at timestamptz not null default now()
);
create index if not exists profiles_email_idx on public.profiles (lower(email));

create table if not exists public.groups (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) > 0),
  currency text not null default 'CLP',
  created_by uuid references auth.users (id) on delete set null,
  created_at timestamptz not null default now()
);

create table if not exists public.group_members (
  id uuid primary key default gen_random_uuid(),
  group_id uuid not null references public.groups (id) on delete cascade,
  user_id uuid references auth.users (id) on delete set null,
  email text,
  display_name text not null check (length(trim(display_name)) > 0),
  created_at timestamptz not null default now(),
  unique (group_id, user_id)
);
create unique index if not exists group_members_group_email_uq
  on public.group_members (group_id, lower(email)) where email is not null;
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
  created_by uuid references auth.users (id) on delete set null,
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
  created_by uuid references auth.users (id) on delete set null,
  created_at timestamptz not null default now(),
  check (from_member <> to_member)
);
create index if not exists settlements_group_idx on public.settlements (group_id);

create table if not exists public.api_tokens (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  name text not null,
  token_hash text not null unique,
  token_prefix text not null,
  created_at timestamptz not null default now(),
  last_used_at timestamptz
);
create index if not exists api_tokens_user_idx on public.api_tokens (user_id);

-- Deleting a group cascades to its members, and from members to their expenses,
-- splits and payments (the app refuses to remove a member who has any of those).
-- These statements upgrade databases created before the cascades were added.
alter table public.expenses drop constraint if exists expenses_paid_by_fkey,
  add constraint expenses_paid_by_fkey foreign key (paid_by) references public.group_members (id) on delete cascade;
alter table public.expense_splits drop constraint if exists expense_splits_member_id_fkey,
  add constraint expense_splits_member_id_fkey foreign key (member_id) references public.group_members (id) on delete cascade;
alter table public.settlements drop constraint if exists settlements_from_member_fkey,
  add constraint settlements_from_member_fkey foreign key (from_member) references public.group_members (id) on delete cascade;
alter table public.settlements drop constraint if exists settlements_to_member_fkey,
  add constraint settlements_to_member_fkey foreign key (to_member) references public.group_members (id) on delete cascade;

alter table public.profiles enable row level security;
alter table public.groups enable row level security;
alter table public.group_members enable row level security;
alter table public.expenses enable row level security;
alter table public.expense_splits enable row level security;
alter table public.settlements enable row level security;
alter table public.api_tokens enable row level security;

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
