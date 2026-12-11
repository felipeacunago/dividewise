"""Business logic shared by the REST API and the MCP server.

Every public function takes the acting user's id and checks group membership.
"""

import asyncio
import hashlib
import re
import secrets
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any

from .db import DBError, db

ZERO_DECIMAL_CURRENCIES = {"CLP", "JPY", "KRW", "PYG", "VND", "ISK", "UGX", "XAF", "XOF"}
SPLIT_TYPES = ("equal", "exact", "percent", "shares")
TOKEN_PREFIX = "dw_"


class ServiceError(Exception):
    status = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFound(ServiceError):
    status = 404


class Forbidden(ServiceError):
    status = 403


@dataclass
class User:
    id: str
    email: str | None
    name: str


# ---------------------------------------------------------------- helpers


def normalize(text: str) -> str:
    """Lowercase and strip accents, for forgiving name matching."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).strip().lower()


def currency_step(currency: str) -> Decimal:
    return Decimal("1") if currency.upper() in ZERO_DECIMAL_CURRENCIES else Decimal("0.01")


def to_decimal(value: Any, field: str = "amount") -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ServiceError(f"Invalid {field}: {value!r}")
    if not result.is_finite():
        raise ServiceError(f"Invalid {field}: {value!r}")
    return result


def money(value: Decimal, currency: str) -> Decimal:
    return value.quantize(currency_step(currency))


def as_number(value: Decimal) -> float | int:
    return int(value) if value == value.to_integral_value() else float(value)


def compute_splits(
    amount: Decimal,
    currency: str,
    split_type: str,
    member_ids: list[str],
    values: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return [{member_id, amount}] that add up exactly to `amount`."""
    if split_type not in SPLIT_TYPES:
        raise ServiceError(f"split_type must be one of {', '.join(SPLIT_TYPES)}")
    member_ids = list(dict.fromkeys(member_ids))
    if not member_ids:
        raise ServiceError("An expense needs at least one participant")
    step = currency_step(currency)
    amount = money(amount, currency)
    values = values or {}

    if split_type == "exact":
        shares = {m: money(to_decimal(values.get(m, 0)), currency) for m in member_ids}
        if any(v < 0 for v in shares.values()):
            raise ServiceError("Split amounts cannot be negative")
        total = sum(shares.values(), Decimal(0))
        if total != amount:
            raise ServiceError(f"Exact amounts add up to {total}, but the expense is {amount}")
        return [{"member_id": m, "amount": shares[m]} for m in member_ids]

    if split_type == "equal":
        weights = {m: Decimal(1) for m in member_ids}
    else:
        weights = {m: to_decimal(values.get(m, 0), "weight") for m in member_ids}
        if any(w < 0 for w in weights.values()):
            raise ServiceError("Percentages and shares cannot be negative")
        if split_type == "percent" and sum(weights.values()) != 100:
            raise ServiceError(f"Percentages must add up to 100 (got {sum(weights.values())})")
    total_weight = sum(weights.values(), Decimal(0))
    if total_weight <= 0:
        raise ServiceError("At least one participant needs a positive share")

    shares = {m: (amount * weights[m] / total_weight).quantize(step, rounding=ROUND_DOWN) for m in member_ids}
    remainder = amount - sum(shares.values(), Decimal(0))
    # Hand out leftover cents one step at a time to participants with weight.
    eligible = [m for m in member_ids if weights[m] > 0]
    i = 0
    while remainder > 0:
        shares[eligible[i % len(eligible)]] += step
        remainder -= step
        i += 1
    return [{"member_id": m, "amount": shares[m]} for m in member_ids]


def simplify_debts(net: dict[str, Decimal], step: Decimal) -> list[dict[str, Any]]:
    """Greedy settle-up: who should pay whom so everyone ends at zero."""
    creditors = sorted(((m, v) for m, v in net.items() if v >= step), key=lambda x: -x[1])
    debtors = sorted(((m, -v) for m, v in net.items() if v <= -step), key=lambda x: -x[1])
    creditors = [list(c) for c in creditors]
    debtors = [list(d) for d in debtors]
    transfers = []
    ci = di = 0
    while ci < len(creditors) and di < len(debtors):
        pay = min(creditors[ci][1], debtors[di][1])
        if pay >= step:
            transfers.append({"from_member": debtors[di][0], "to_member": creditors[ci][0], "amount": pay})
        creditors[ci][1] -= pay
        debtors[di][1] -= pay
        if creditors[ci][1] < step:
            ci += 1
        if debtors[di][1] < step:
            di += 1
    return transfers


def parse_date(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ServiceError(f"Invalid date {value!r}, expected YYYY-MM-DD")


# ---------------------------------------------------------------- users


def default_name(email: str) -> str:
    local = email.split("@")[0]
    return " ".join(p.capitalize() for p in re.split(r"[._+-]+", local) if p) or email


async def user_for_email(email: str) -> User:
    """Find the user for an IAP-verified email, creating it on the first visit."""
    email = email.strip().lower()
    row = await db.select_one("users", {"email": f"eq.{email}"})
    if row is None:
        try:
            row = (await db.insert("users", {"email": email, "display_name": default_name(email)}))[0]
        except DBError:
            row = await db.select_one("users", {"email": f"eq.{email}"})  # created concurrently
            if row is None:
                raise
        # Claim the group invitations that were sent to this email before the first visit.
        pending = await db.select("group_members", {"email": f"eq.{email}", "user_id": "is.null", "select": "id"})
        for member in pending:
            try:
                await db.update("group_members", {"id": f"eq.{member['id']}"}, {"user_id": row["id"]})
            except DBError:
                pass  # already a member of that group through another row
    return User(id=row["id"], email=email, name=row["display_name"])


async def user_by_id(user_id: str) -> User | None:
    row = await db.select_one("users", {"id": f"eq.{user_id}"})
    return User(id=row["id"], email=row["email"], name=row["display_name"]) if row else None


async def update_profile(user: User, display_name: str) -> dict[str, Any]:
    display_name = (display_name or "").strip()
    if not display_name:
        raise ServiceError("Name cannot be empty")
    rows = await db.update("users", {"id": f"eq.{user.id}"}, {"display_name": display_name})
    return rows[0] if rows else {}


# ---------------------------------------------------------------- groups & members


async def _membership(user: User, group_id: str) -> dict[str, Any]:
    member = await db.select_one("group_members", {"group_id": f"eq.{group_id}", "user_id": f"eq.{user.id}"})
    if member is None:
        raise Forbidden("You are not a member of this group")
    return member


async def _group(group_id: str) -> dict[str, Any]:
    group = await db.select_one("groups", {"id": f"eq.{group_id}"})
    if group is None:
        raise NotFound("Group not found")
    return group


async def _members(group_id: str) -> list[dict[str, Any]]:
    return await db.select("group_members", {"group_id": f"eq.{group_id}", "order": "created_at.asc"})


async def list_groups(user: User) -> list[dict[str, Any]]:
    rows = await db.select(
        "group_members",
        {"user_id": f"eq.{user.id}", "select": "id,groups(id,name,currency,created_at)"},
    )
    groups = [r["groups"] | {"my_member_id": r["id"]} for r in rows if r.get("groups")]

    async def with_balance(g: dict[str, Any]) -> dict[str, Any]:
        balances = await _balances(g["id"], g["currency"])
        g["my_balance"] = as_number(balances["net"].get(g["my_member_id"], Decimal(0)))
        return g

    groups = await asyncio.gather(*(with_balance(g) for g in groups))
    return sorted(groups, key=lambda g: g["created_at"], reverse=True)


async def create_group(user: User, name: str, currency: str = "CLP") -> dict[str, Any]:
    name = (name or "").strip()
    currency = (currency or "CLP").strip().upper()
    if not name:
        raise ServiceError("Group name cannot be empty")
    if len(currency) != 3 or not currency.isalpha():
        raise ServiceError("Currency must be a 3-letter ISO code, e.g. CLP")
    group = (await db.insert("groups", {"name": name, "currency": currency, "created_by": user.id}))[0]
    await db.insert(
        "group_members",
        {"group_id": group["id"], "user_id": user.id, "email": user.email, "display_name": user.name},
    )
    return group


async def rename_group(user: User, group_id: str, name: str) -> dict[str, Any]:
    await _membership(user, group_id)
    name = (name or "").strip()
    if not name:
        raise ServiceError("Group name cannot be empty")
    return (await db.update("groups", {"id": f"eq.{group_id}"}, {"name": name}))[0]


async def delete_group(user: User, group_id: str) -> None:
    group = await _group(group_id)
    await _membership(user, group_id)
    if group.get("created_by") != user.id:
        raise Forbidden("Only the group creator can delete it")
    await db.delete("groups", {"id": f"eq.{group_id}"})


async def add_member(user: User, group_id: str, display_name: str, email: str | None = None) -> dict[str, Any]:
    await _membership(user, group_id)
    display_name = (display_name or "").strip()
    email = (email or "").strip().lower() or None
    if not display_name:
        raise ServiceError("Member name cannot be empty")
    members = await _members(group_id)
    if any(normalize(m["display_name"]) == normalize(display_name) for m in members):
        raise ServiceError(f"There is already a member called {display_name}")
    if email and any((m.get("email") or "").lower() == email for m in members):
        raise ServiceError(f"{email} is already in the group")
    row: dict[str, Any] = {"group_id": group_id, "display_name": display_name, "email": email}
    if email:
        existing = await db.select_one("users", {"email": f"eq.{email}"})
        if existing:
            if any(m.get("user_id") == existing["id"] for m in members):
                raise ServiceError(f"{email} is already in the group")
            row["user_id"] = existing["id"]
    return (await db.insert("group_members", row))[0]


async def remove_member(user: User, group_id: str, member_id: str) -> None:
    await _membership(user, group_id)
    member = await db.select_one("group_members", {"id": f"eq.{member_id}", "group_id": f"eq.{group_id}"})
    if member is None:
        raise NotFound("Member not found")
    used = await asyncio.gather(
        db.select_one("expenses", {"paid_by": f"eq.{member_id}", "select": "id"}),
        db.select_one("expense_splits", {"member_id": f"eq.{member_id}", "select": "expense_id"}),
        db.select_one("settlements", {"or": f"(from_member.eq.{member_id},to_member.eq.{member_id})", "select": "id"}),
    )
    if any(used):
        raise ServiceError("This member has expenses or payments and cannot be removed")
    await db.delete("group_members", {"id": f"eq.{member_id}"})


async def _balances(group_id: str, currency: str) -> dict[str, Any]:
    expenses, settlements = await asyncio.gather(
        db.select(
            "expenses",
            {"group_id": f"eq.{group_id}", "select": "amount,paid_by,expense_splits(member_id,amount)"},
        ),
        db.select("settlements", {"group_id": f"eq.{group_id}", "select": "from_member,to_member,amount"}),
    )
    net: dict[str, Decimal] = {}
    paid: dict[str, Decimal] = {}
    owed: dict[str, Decimal] = {}
    for e in expenses:
        amount = Decimal(str(e["amount"]))
        net[e["paid_by"]] = net.get(e["paid_by"], Decimal(0)) + amount
        paid[e["paid_by"]] = paid.get(e["paid_by"], Decimal(0)) + amount
        for s in e.get("expense_splits") or []:
            share = Decimal(str(s["amount"]))
            net[s["member_id"]] = net.get(s["member_id"], Decimal(0)) - share
            owed[s["member_id"]] = owed.get(s["member_id"], Decimal(0)) + share
    for s in settlements:
        amount = Decimal(str(s["amount"]))
        net[s["from_member"]] = net.get(s["from_member"], Decimal(0)) + amount
        net[s["to_member"]] = net.get(s["to_member"], Decimal(0)) - amount
    return {"net": net, "paid": paid, "owed": owed, "step": currency_step(currency)}


async def group_detail(user: User, group_id: str) -> dict[str, Any]:
    me = await _membership(user, group_id)
    group, members = await asyncio.gather(_group(group_id), _members(group_id))
    b = await _balances(group_id, group["currency"])
    zero = Decimal(0)
    return {
        "group": group,
        "me": me,
        "members": [
            m
            | {
                "balance": as_number(b["net"].get(m["id"], zero)),
                "total_paid": as_number(b["paid"].get(m["id"], zero)),
                "total_share": as_number(b["owed"].get(m["id"], zero)),
            }
            for m in members
        ],
        "suggested_payments": [
            t | {"amount": as_number(t["amount"])} for t in simplify_debts(b["net"], b["step"])
        ],
    }


# ---------------------------------------------------------------- expenses


async def list_expenses(user: User, group_id: str, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    await _membership(user, group_id)
    return await db.select(
        "expenses",
        {
            "group_id": f"eq.{group_id}",
            "select": "*,expense_splits(member_id,amount)",
            "order": "expense_date.desc,created_at.desc",
            "limit": str(max(1, min(limit, 500))),
            "offset": str(max(0, offset)),
        },
    )


async def save_expense(
    user: User,
    group_id: str,
    *,
    description: str,
    amount: Any,
    paid_by: str,
    participants: list[str] | None = None,
    split_type: str = "equal",
    split_values: dict[str, Any] | None = None,
    expense_date: Any = None,
    category: str | None = None,
    notes: str | None = None,
    source: str = "web",
    expense_id: str | None = None,
) -> dict[str, Any]:
    await _membership(user, group_id)
    group, members = await asyncio.gather(_group(group_id), _members(group_id))
    member_ids = {m["id"] for m in members}
    description = (description or "").strip()
    if not description:
        raise ServiceError("Description cannot be empty")
    total = money(to_decimal(amount), group["currency"])
    if total <= 0:
        raise ServiceError("Amount must be greater than zero")
    if paid_by not in member_ids:
        raise ServiceError("The payer is not a member of this group")
    participants = participants or [m["id"] for m in members]
    unknown = [p for p in participants if p not in member_ids]
    if unknown:
        raise ServiceError("Some participants are not members of this group")
    splits = compute_splits(total, group["currency"], split_type, participants, split_values)

    expense_id = await db.rpc(
        "save_expense",
        {
            "p_expense_id": expense_id,
            "p_group_id": group_id,
            "p_description": description,
            "p_amount": str(total),
            "p_paid_by": paid_by,
            "p_split_type": split_type,
            "p_category": (category or None),
            "p_notes": (notes or None),
            "p_expense_date": parse_date(expense_date),
            "p_source": source,
            "p_created_by": user.id,
            "p_splits": [{"member_id": s["member_id"], "amount": str(s["amount"])} for s in splits],
        },
    )
    row = await db.select_one("expenses", {"id": f"eq.{expense_id}", "select": "*,expense_splits(member_id,amount)"})
    return row or {"id": expense_id}


async def _expense(expense_id: str) -> dict[str, Any]:
    expense = await db.select_one("expenses", {"id": f"eq.{expense_id}"})
    if expense is None:
        raise NotFound("Expense not found")
    return expense


async def update_expense(user: User, expense_id: str, **fields: Any) -> dict[str, Any]:
    expense = await _expense(expense_id)
    return await save_expense(user, expense["group_id"], expense_id=expense_id, **fields)


async def delete_expense(user: User, expense_id: str) -> dict[str, Any]:
    expense = await _expense(expense_id)
    await _membership(user, expense["group_id"])
    await db.delete("expenses", {"id": f"eq.{expense_id}"})
    return expense


# ---------------------------------------------------------------- settlements


async def list_settlements(user: User, group_id: str) -> list[dict[str, Any]]:
    await _membership(user, group_id)
    return await db.select(
        "settlements", {"group_id": f"eq.{group_id}", "order": "settled_on.desc,created_at.desc"}
    )


async def create_settlement(
    user: User,
    group_id: str,
    from_member: str,
    to_member: str,
    amount: Any,
    settled_on: Any = None,
    notes: str | None = None,
) -> dict[str, Any]:
    await _membership(user, group_id)
    group, members = await asyncio.gather(_group(group_id), _members(group_id))
    ids = {m["id"] for m in members}
    if from_member not in ids or to_member not in ids:
        raise ServiceError("Both people must be members of this group")
    if from_member == to_member:
        raise ServiceError("A payment needs two different people")
    total = money(to_decimal(amount), group["currency"])
    if total <= 0:
        raise ServiceError("Amount must be greater than zero")
    row = {
        "group_id": group_id,
        "from_member": from_member,
        "to_member": to_member,
        "amount": str(total),
        "notes": notes or None,
        "created_by": user.id,
    }
    if parse_date(settled_on):
        row["settled_on"] = parse_date(settled_on)
    return (await db.insert("settlements", row))[0]


async def delete_settlement(user: User, settlement_id: str) -> None:
    row = await db.select_one("settlements", {"id": f"eq.{settlement_id}"})
    if row is None:
        raise NotFound("Payment not found")
    await _membership(user, row["group_id"])
    await db.delete("settlements", {"id": f"eq.{settlement_id}"})


# ---------------------------------------------------------------- API tokens


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


TOKEN_LIFETIMES_DAYS = (30, 90, 365)  # None (never expires) is also allowed
LAST_USED_RESOLUTION = timedelta(minutes=5)


async def list_tokens(user: User) -> list[dict[str, Any]]:
    return await db.select(
        "api_tokens",
        {
            "user_id": f"eq.{user.id}",
            "select": "id,name,token_prefix,created_at,last_used_at,expires_at",
            "order": "created_at.desc",
        },
    )


async def create_token(user: User, name: str, expires_in_days: int | None = 90) -> dict[str, Any]:
    name = (name or "").strip() or "Claude"
    if expires_in_days is not None and expires_in_days not in TOKEN_LIFETIMES_DAYS:
        raise ServiceError(f"expires_in_days must be one of {TOKEN_LIFETIMES_DAYS} or null")
    expires_at = (
        (datetime.now(timezone.utc) + timedelta(days=expires_in_days)).isoformat() if expires_in_days else None
    )
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = (
        await db.insert(
            "api_tokens",
            {
                "user_id": user.id,
                "name": name,
                "token_hash": hash_token(token),
                "token_prefix": token[:10],
                "expires_at": expires_at,
            },
        )
    )[0]
    return {
        "id": row["id"],
        "name": name,
        "token": token,
        "token_prefix": row["token_prefix"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
    }


async def revoke_token(user: User, token_id: str) -> None:
    deleted = await db.delete("api_tokens", {"id": f"eq.{token_id}", "user_id": f"eq.{user.id}"})
    if not deleted:
        raise NotFound("Token not found")


async def user_from_token(token: str) -> User | None:
    """The owner of a valid (existing, unexpired) token, or None."""
    now = datetime.now(timezone.utc)
    row = await db.select_one(
        "api_tokens",
        {
            "token_hash": f"eq.{hash_token(token)}",
            "or": f"(expires_at.is.null,expires_at.gt.\"{now.isoformat()}\")",
            "select": "id,user_id,last_used_at,users(email,display_name)",
        },
    )
    if row is None or not row.get("users"):
        return None
    last_used = row.get("last_used_at")
    if last_used is None or now - datetime.fromisoformat(last_used) > LAST_USED_RESOLUTION:
        try:
            await db.update("api_tokens", {"id": f"eq.{row['id']}"}, {"last_used_at": now.isoformat()})
        except DBError:
            pass
    return User(id=row["user_id"], email=row["users"]["email"], name=row["users"]["display_name"])
