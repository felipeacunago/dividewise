"""MCP server: lets an assistant (e.g. Claude) read groups and add expenses for the signed-in user.

Authentication (always as `Authorization: Bearer ...`, never in the URL):
  * OAuth 2.1 access tokens issued after the consent screen (see app/oauth.py), or
  * static "dw_" API tokens created in Ajustes.
"""

import functools
from decimal import Decimal
from typing import Any

from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from . import oauth, service
from .config import settings
from .db import DBError
from .service import ServiceError, User, normalize

_mcp_base = settings.mcp_public_url or "http://localhost:8081"

mcp = MCPServer(
    name="DivideWise",
    auth_server_provider=oauth.provider,
    auth=AuthSettings(
        issuer_url=_mcp_base,
        resource_server_url=f"{_mcp_base}/mcp",
        service_documentation_url=settings.web_public_url or None,
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[oauth.SCOPE], default_scopes=[oauth.SCOPE]
        ),
        revocation_options=RevocationOptions(enabled=True),
        required_scopes=[oauth.SCOPE],
        # Static dw_ tokens are not bound to a resource; OAuth tokens are only issued by us for /mcp.
        validate_token_resource=False,
    ),
    instructions=(
        "DivideWise is a shared-expenses app (like Splitwise). Use these tools to record expenses "
        "and payments in the user's groups. Groups and people can be referred to by name; matching "
        "ignores case and accents. The user themself is 'me'. Every expense and payment has its own "
        "currency, by default the group's; balances are kept per currency and never converted. "
        "Before adding an expense, call list_groups if you are unsure which group it belongs to, and "
        "get_group to see member names. Confirm ambiguous splits with the user."
    ),
)


# ---------------------------------------------------------------- helpers


def tool(fn):
    """Register an MCP tool whose expected failures reach the model with their message.

    The SDK hides the text of any exception that is not a ToolError, so the model
    would only see "Error executing tool"; translate our errors into ToolError.
    """

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except ServiceError as exc:
            raise ToolError(exc.message) from exc
        except DBError as exc:
            raise ToolError(f"Database error: {exc.message}") from exc

    return mcp.tool()(wrapper)



async def _user(ctx: Context) -> User:
    """The owner of the token the SDK's bearer-auth middleware verified for this request."""
    request = ctx.request_context.request
    authenticated = (getattr(request, "scope", None) or {}).get("user")
    access_token = getattr(authenticated, "access_token", None)
    if access_token is None or not access_token.subject:
        raise ServiceError("Not authenticated")
    user = await service.user_by_id(access_token.subject)
    if user is None:
        raise ServiceError("User not found")
    return user


async def _find_group(user: User, group: str) -> dict[str, Any]:
    groups = await service.list_groups(user)
    if not groups:
        raise ServiceError("You have no groups yet. Create one with create_group.")
    by_id = [g for g in groups if g["id"] == group]
    if by_id:
        return by_id[0]
    key = normalize(group)
    exact = [g for g in groups if normalize(g["name"]) == key]
    partial = exact or [g for g in groups if key and key in normalize(g["name"])]
    if len(partial) == 1:
        return partial[0]
    names = ", ".join(g["name"] for g in (partial or groups))
    if partial:
        raise ServiceError(f"'{group}' matches several groups: {names}. Be more specific.")
    raise ServiceError(f"No group matches '{group}'. Your groups: {names}")


ME_WORDS = {"me", "yo", "i", "myself", "mi"}


def _match_member(members: list[dict[str, Any]], who: str, me_id: str | None) -> dict[str, Any] | None:
    """The member `who` refers to, None if nobody matches; raises if several match."""
    key = normalize(who)
    if key in ME_WORDS:
        return next((m for m in members if m["id"] == me_id), None)
    for m in members:
        if m["id"] == who:
            return m
    exact = [m for m in members if normalize(m["display_name"]) == key or normalize(m.get("email") or "") == key]
    if len(exact) == 1:
        return exact[0]
    partial = exact or [m for m in members if key and key in normalize(m["display_name"])]
    if len(partial) == 1:
        return partial[0]
    if partial:
        raise ServiceError(f"'{who}' matches several members: {', '.join(m['display_name'] for m in partial)}")
    return None


def _find_member(members: list[dict[str, Any]], who: str, me_id: str) -> dict[str, Any]:
    member = _match_member(members, who, me_id)
    if member is None:
        raise ServiceError(f"No member matches '{who}'. Members: {', '.join(m['display_name'] for m in members)}")
    return member


def _num(value: Any) -> float | int:
    return service.as_number(Decimal(str(value)))


def _pending(balances: list[dict[str, Any]]) -> dict[str, Any]:
    return {b["currency"]: b["balance"] for b in balances if b["balance"]}


def _summarize_group(detail: dict[str, Any]) -> dict[str, Any]:
    names = {m["id"]: m["display_name"] for m in detail["members"]}
    return {
        "group_id": detail["group"]["id"],
        "name": detail["group"]["name"],
        "default_currency": detail["group"]["currency"],
        "you_are": names[detail["me"]["id"]],
        "members": [
            {
                "member_id": m["id"],
                "name": m["display_name"],
                "email": m.get("email"),
                "has_account": bool(m.get("user_id")),
                "balances": _pending(m["balances"]),
            }
            for m in detail["members"]
        ],
        "balance_note": "Per currency. Positive = is owed money; negative = owes money; empty = settled up.",
        "suggested_payments": [
            {"from": names[t["from_member"]], "to": names[t["to_member"]], "amount": t["amount"], "currency": t["currency"]}
            for t in detail["suggested_payments"]
        ],
    }


def _describe_expense(expense: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    return {
        "expense_id": expense["id"],
        "date": expense["expense_date"],
        "description": expense["description"],
        "amount": _num(expense["amount"]),
        "currency": expense["currency"],
        "paid_by": names.get(expense["paid_by"], expense["paid_by"]),
        "category": expense.get("category"),
        "split_type": expense.get("split_type"),
        "split": {names.get(s["member_id"], s["member_id"]): _num(s["amount"]) for s in expense.get("expense_splits") or []},
        "notes": expense.get("notes"),
    }


# ---------------------------------------------------------------- tools


@tool
async def list_groups(ctx: Context) -> dict[str, Any]:
    """List the user's groups with their default currency and the user's balance in each, per currency
    (empty = settled up, positive = others owe the user, negative = the user owes)."""
    user = await _user(ctx)
    groups = await service.list_groups(user)
    return {
        "groups": [
            {
                "group_id": g["id"],
                "name": g["name"],
                "default_currency": g["currency"],
                "my_balances": {b["currency"]: b["amount"] for b in g["my_balances"]},
            }
            for g in groups
        ]
    }


@tool
async def get_group(group: str, ctx: Context) -> dict[str, Any]:
    """Members, balances and suggested payments to settle up for one group.

    Args:
        group: group name (or part of it) or group id.
    """
    user = await _user(ctx)
    g = await _find_group(user, group)
    return _summarize_group(await service.group_detail(user, g["id"]))


@tool
async def create_group(name: str, ctx: Context, currency: str = "CLP") -> dict[str, Any]:
    """Create a new group with the user as its first member.

    Args:
        name: group name, e.g. "Viaje a Pucón".
        currency: default currency for the group's expenses, 3-letter ISO code (default CLP).
            Individual expenses can use any other currency.
    """
    user = await _user(ctx)
    group = await service.create_group(user, name, currency)
    return {"group_id": group["id"], "name": group["name"], "currency": group["currency"]}


@tool
async def add_member(group: str, name: str, ctx: Context, email: str | None = None) -> dict[str, Any]:
    """Add a person to a group. If an email is given, they are linked to their account
    when they sign up or log in with it.

    Args:
        group: group name or id.
        name: display name for the person.
        email: optional email address.
    """
    user = await _user(ctx)
    g = await _find_group(user, group)
    member = await service.add_member(user, g["id"], name, email)
    return {"member_id": member["id"], "name": member["display_name"], "group": g["name"]}


@tool
async def add_expense(
    group: str,
    description: str,
    amount: float,
    ctx: Context,
    currency: str | None = None,
    paid_by: str = "me",
    split_between: list[str] | None = None,
    split_type: str = "equal",
    split_values: dict[str, float] | None = None,
    date: str | None = None,
    category: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Record a shared expense.

    Args:
        group: group name or id.
        description: what it was for, e.g. "Supermercado".
        amount: total amount, in `currency`.
        currency: 3-letter ISO code the expense was paid in. Default: the group's currency.
        paid_by: who paid: a member name, or "me" (default).
        split_between: member names sharing the cost. Default: every member of the group.
        split_type: "equal" (default), "exact" (amounts per person), "percent" (must add up to 100)
            or "shares" (weights, e.g. 2 and 1).
        split_values: for exact/percent/shares, a map of member name -> value. Members not listed
            in split_between are added automatically.
        date: expense date YYYY-MM-DD (default today).
        category: optional, e.g. comida, transporte, alojamiento, supermercado, entretenimiento,
            servicios, otros.
        notes: optional free text.
    """
    user = await _user(ctx)
    g = await _find_group(user, group)
    detail = await service.group_detail(user, g["id"])
    members, me_id = detail["members"], detail["me"]["id"]

    payer = _find_member(members, paid_by, me_id)
    resolved_values: dict[str, Any] | None = None
    participants: list[str] = []
    if split_values:
        resolved_values = {}
        for who, value in split_values.items():
            m = _find_member(members, who, me_id)
            resolved_values[m["id"]] = value
            participants.append(m["id"])
    for who in split_between or []:
        m = _find_member(members, who, me_id)
        if m["id"] not in participants:
            participants.append(m["id"])
    if not participants:
        participants = [m["id"] for m in members]

    expense = await service.save_expense(
        user,
        g["id"],
        description=description,
        amount=amount,
        currency=currency,
        paid_by=payer["id"],
        participants=participants,
        split_type=split_type,
        split_values=resolved_values,
        expense_date=date,
        category=category,
        notes=notes,
        source="mcp",
    )
    names = {m["id"]: m["display_name"] for m in members}
    return {"saved": True, "group": g["name"], **_describe_expense(expense, names)}


@tool
async def list_expenses(group: str, ctx: Context, limit: int = 20) -> dict[str, Any]:
    """Most recent expenses in a group, newest first.

    Args:
        group: group name or id.
        limit: how many to return (default 20, max 200).
    """
    user = await _user(ctx)
    g = await _find_group(user, group)
    detail = await service.group_detail(user, g["id"])
    names = {m["id"]: m["display_name"] for m in detail["members"]}
    expenses = await service.list_expenses(user, g["id"], limit=max(1, min(limit, 200)))
    return {"group": g["name"], "expenses": [_describe_expense(e, names) for e in expenses]}


@tool
async def update_expense(
    expense_id: str,
    ctx: Context,
    description: str | None = None,
    amount: float | None = None,
    currency: str | None = None,
    paid_by: str | None = None,
    split_between: list[str] | None = None,
    split_type: str | None = None,
    split_values: dict[str, float] | None = None,
    date: str | None = None,
    category: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Change an existing expense. Only the fields given are changed; if amount changes and no
    new split is given, the previous participants are kept and the split is recalculated equally
    unless the previous split type was equal.

    Args:
        expense_id: id from list_expenses.
        (other args as in add_expense)
    """
    user = await _user(ctx)
    current = (await service.db.select(
        "expenses", {"id": f"eq.{expense_id}", "select": "*,expense_splits(member_id,amount)"}
    ) or [None])[0]
    if current is None:
        raise ServiceError("Expense not found")
    detail = await service.group_detail(user, current["group_id"])
    members, me_id = detail["members"], detail["me"]["id"]

    new_type = split_type or current["split_type"]
    participants = [s["member_id"] for s in current.get("expense_splits") or []]
    values: dict[str, Any] | None = None
    if split_values or split_between:
        participants = []
        if split_values:
            values = {}
            for who, value in split_values.items():
                m = _find_member(members, who, me_id)
                values[m["id"]] = value
                participants.append(m["id"])
        for who in split_between or []:
            m = _find_member(members, who, me_id)
            if m["id"] not in participants:
                participants.append(m["id"])
    elif new_type != "equal":
        if amount is None and not split_type:
            values = {s["member_id"]: s["amount"] for s in current.get("expense_splits") or []}
            new_type = "exact"
        else:
            new_type = "equal"

    expense = await service.update_expense(
        user,
        expense_id,
        description=description or current["description"],
        amount=amount if amount is not None else current["amount"],
        currency=currency,
        paid_by=_find_member(members, paid_by, me_id)["id"] if paid_by else current["paid_by"],
        participants=participants,
        split_type=new_type,
        split_values=values,
        expense_date=date or current["expense_date"],
        category=category if category is not None else current.get("category"),
        notes=notes if notes is not None else current.get("notes"),
    )
    names = {m["id"]: m["display_name"] for m in members}
    return {"updated": True, **_describe_expense(expense, names)}


@tool
async def delete_expense(expense_id: str, ctx: Context) -> dict[str, Any]:
    """Delete an expense by id (get ids from list_expenses)."""
    user = await _user(ctx)
    expense = await service.delete_expense(user, expense_id)
    return {"deleted": True, "description": expense["description"], "amount": _num(expense["amount"]), "currency": expense["currency"]}


@tool
async def record_payment(
    group: str,
    from_person: str,
    to_person: str,
    amount: float,
    ctx: Context,
    currency: str | None = None,
    date: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Record that one member paid another back (settling a debt).

    Args:
        group: group name or id.
        from_person: who paid (name or "me").
        to_person: who received the money (name or "me").
        amount: amount paid, in `currency`.
        currency: 3-letter ISO code. Default: the group's currency. It only settles debt in that
            same currency, so use the one shown in get_group's suggested_payments.
        date: YYYY-MM-DD, default today.
        notes: optional.
    """
    user = await _user(ctx)
    g = await _find_group(user, group)
    detail = await service.group_detail(user, g["id"])
    members, me_id = detail["members"], detail["me"]["id"]
    payer = _find_member(members, from_person, me_id)
    receiver = _find_member(members, to_person, me_id)
    row = await service.create_settlement(user, g["id"], payer["id"], receiver["id"], amount, date, notes, currency)
    return {
        "saved": True,
        "payment_id": row["id"],
        "from": payer["display_name"],
        "to": receiver["display_name"],
        "amount": _num(row["amount"]),
        "currency": row["currency"],
    }


# ---------------------------------------------------------------- search & reports


async def _filters(
    user: User,
    groups: list[str] | None,
    period: str | None,
    date_from: str | None,
    date_to: str | None,
    text: str | None,
    categories: list[str] | None,
    paid_by: list[str] | None,
    participants: list[str] | None,
    min_amount: float | None,
    max_amount: float | None,
    involving_me: bool,
) -> dict[str, Any]:
    """Turn the tools' human-friendly arguments (names, periods) into validated SQL filters."""
    group_ids = [(await _find_group(user, g))["id"] for g in groups] if groups else None
    member_filters: dict[str, list[str]] = {}
    if paid_by or participants:
        members = await service.members_of_user_groups(user, group_ids)
        by_group: dict[str, list[dict[str, Any]]] = {}
        for m in members:
            by_group.setdefault(m["group_id"], []).append(m)
        my_ids = {gid: next((m["id"] for m in ms if m.get("user_id") == user.id), None) for gid, ms in by_group.items()}
        for key, names in (("paid_by", paid_by), ("participants", participants)):
            ids: list[str] = []
            for name in names or []:
                # A person is a separate member row in each group: collect every group's match.
                matched = [m["id"] for gid, ms in by_group.items() if (m := _match_member(ms, name, my_ids[gid]))]
                if not matched:
                    raise ServiceError(f"No member called '{name}' in the selected groups")
                ids += matched
            if ids:
                member_filters[key] = ids
    return service.build_filters(
        group_ids=group_ids,
        period=period,
        date_from=date_from,
        date_to=date_to,
        text=text,
        categories=categories,
        paid_by=member_filters.get("paid_by"),
        participants=member_filters.get("participants"),
        min_amount=min_amount,
        max_amount=max_amount,
        involving_me=involving_me,
    )


FILTER_DOC = """
    Filters (all optional, combined with AND):
        groups: group names or ids; default all of the user's groups.
        period: today, yesterday, this_week, last_week, this_month, last_month, this_year,
            last_year, last_7_days, last_30_days, last_90_days (weeks start Monday). Or use:
        date_from / date_to: YYYY-MM-DD, inclusive.
        text: words in the description or notes (case- and accent-insensitive).
        categories: e.g. comida, supermercado, transporte, alojamiento, entretenimiento,
            servicios, otros.
        paid_by: member names or "me" (who paid).
        participants: member names or "me" (who shares the cost).
        min_amount / max_amount: total expense amount, in each expense's own currency.
        involving_me: only expenses the user paid or has a share in."""


def _with_filter_doc(fn):
    fn.__doc__ = (fn.__doc__ or "") + FILTER_DOC
    return fn


@tool
@_with_filter_doc
async def search_expenses(
    ctx: Context,
    groups: list[str] | None = None,
    period: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    text: str | None = None,
    categories: list[str] | None = None,
    paid_by: list[str] | None = None,
    participants: list[str] | None = None,
    min_amount: float | None = None,
    max_amount: float | None = None,
    involving_me: bool = False,
    sort: str = "date_desc",
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Find expenses across the user's groups. Returns matching rows (each with the user's own
    share) plus total_count and has_more for paging. Use spending_summary for totals instead of
    adding up pages of results.

    sort: date_desc (default), date_asc, amount_desc, amount_asc. limit: max 200. offset: for paging.
    """
    user = await _user(ctx)
    filters = await _filters(
        user, groups, period, date_from, date_to, text, categories, paid_by, participants,
        min_amount, max_amount, involving_me,
    )
    result = await service.search_expenses(user, filters, sort, limit, offset)
    return {
        "date_from": filters.get("date_from"),
        "date_to": filters.get("date_to"),
        "total_count": result["total_count"],
        "has_more": result["has_more"],
        "expenses": [
            {
                "expense_id": r["expense_id"],
                "date": r["expense_date"],
                "group": r["group_name"],
                "description": r["description"],
                "category": r["category"],
                "amount": _num(r["amount"]),
                "currency": r["currency"],
                "paid_by": r["paid_by_name"],
                "my_share": _num(r["my_share"]),
                "i_paid": r["i_paid"],
                **({"notes": r["notes"]} if r.get("notes") else {}),
            }
            for r in result["rows"]
        ],
    }


@tool
@_with_filter_doc
async def spending_summary(
    ctx: Context,
    group_by: str = "none",
    groups: list[str] | None = None,
    period: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    text: str | None = None,
    categories: list[str] | None = None,
    paid_by: list[str] | None = None,
    participants: list[str] | None = None,
    min_amount: float | None = None,
    max_amount: float | None = None,
    involving_me: bool = False,
) -> dict[str, Any]:
    """Totals of expenses matching the filters, computed in the database, e.g. "how much did I
    spend on food last month" or "spending per month this year".

    Each row has, per currency (amounts in different currencies are never added together):
        my_share: the user's part of the expenses (what they consumed) - usually "how much I spent".
        i_paid: what the user paid out of pocket for these expenses.
        group_total: full amount of the matching expenses, everyone included.
        expense_count.
    Payments between members (record_payment) are not spending and are not included.

    group_by: none (default), day, week (Monday start), month, year, category, group, payer.
    """
    user = await _user(ctx)
    filters = await _filters(
        user, groups, period, date_from, date_to, text, categories, paid_by, participants,
        min_amount, max_amount, involving_me,
    )
    rows = await service.spending_summary(user, filters, group_by)
    totals: dict[str, dict[str, Any]] = {}
    for r in rows:
        t = totals.setdefault(r["currency"], {"currency": r["currency"], "expense_count": 0, "group_total": Decimal(0), "my_share": Decimal(0), "i_paid": Decimal(0)})
        t["expense_count"] += r["expense_count"]
        for k in ("group_total", "my_share", "i_paid"):
            t[k] += Decimal(str(r[k]))
    return {
        "group_by": group_by,
        "date_from": filters.get("date_from"),
        "date_to": filters.get("date_to"),
        "rows": [
            {
                "bucket": r["bucket"],
                "currency": r["currency"],
                "expense_count": r["expense_count"],
                "my_share": _num(r["my_share"]),
                "i_paid": _num(r["i_paid"]),
                "group_total": _num(r["group_total"]),
            }
            for r in rows
        ],
        "totals_by_currency": [
            {**t, **{k: _num(t[k]) for k in ("group_total", "my_share", "i_paid")}} for t in totals.values()
        ],
    }


# ---------------------------------------------------------------- ASGI app

# Includes /mcp (bearer auth required; a 401 tells clients where to sign in) and the OAuth
# endpoints: /.well-known/oauth-protected-resource/mcp, /.well-known/oauth-authorization-server,
# /register, /authorize, /token and /revoke.
mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
