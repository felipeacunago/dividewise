-- Multi-currency groups: every expense and payment now has its own currency.
-- groups.currency stays as the default for new expenses.
--
-- Existing rows take their group's currency, so balances do not change. Safe to run before
-- deploying the matching app version: the previous version keeps working, because a missing
-- currency falls back to the group's.

begin;

alter table public.expenses add column currency text;
alter table public.settlements add column currency text;

update public.expenses e set currency = g.currency from public.groups g where g.id = e.group_id;
update public.settlements s set currency = g.currency from public.groups g where g.id = s.group_id;

alter table public.expenses
  alter column currency set not null,
  add constraint expenses_currency_check check (currency ~ '^[A-Z]{3}$');
alter table public.settlements
  alter column currency set not null,
  add constraint settlements_currency_check check (currency ~ '^[A-Z]{3}$');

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

-- The new parameter changes the signature, so drop the old version instead of leaving an overload.
drop function public.save_expense(uuid, uuid, text, numeric, uuid, text, text, text, date, text, uuid, jsonb);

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

-- Search and reports: use the expense's currency instead of the group's.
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

-- Make the API see the new columns and signature right away.
notify pgrst, 'reload schema';

commit;
