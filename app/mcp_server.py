"""MCP server: lets an assistant (e.g. Claude) read groups and add expenses for the token's owner.

Authentication: send a DivideWise API token as `Authorization: Bearer dw_...`.
Tokens are only accepted in the header: URLs end up in request logs.
"""

from decimal import Decimal
from typing import Any

import functools

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

from . import auth, service
from .db import DBError
from .service import ServiceError, User, normalize

mcp = MCPServer(
    name="DivideWise",
    instructions=(
        "DivideWise is a shared-expenses app (like Splitwise). Use these tools to record expenses "
        "and payments in the user's groups. Groups and people can be referred to by name; matching "
        "ignores case and accents. The user themself is 'me'. Amounts are in the group's currency. "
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



_STATE_KEY = "dividewise_user"


async def _user(ctx: Context) -> User:
    """The user that require_token authenticated for this HTTP request."""
    request = ctx.request_context.request
    user = (getattr(request, "scope", None) or {}).get("state", {}).get(_STATE_KEY)
    if user is not None:
        return user
    # Not expected (require_token always runs first), but never act without a check.
    headers = getattr(request, "headers", None) or {}
    try:
        return await auth.user_from_api_token(auth.bearer(headers.get("authorization")))
    except auth.AuthError as exc:
        raise ServiceError(str(exc))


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


def _find_member(members: list[dict[str, Any]], who: str, me_id: str) -> dict[str, Any]:
    key = normalize(who)
    if key in {"me", "yo", "i", "myself", "mi"}:
        return next(m for m in members if m["id"] == me_id)
    for m in members:
        if m["id"] == who:
            return m
    exact = [m for m in members if normalize(m["display_name"]) == key or normalize(m.get("email") or "") == key]
    if len(exact) == 1:
        return exact[0]
    partial = [m for m in members if key and key in normalize(m["display_name"])]
    if len(partial) == 1:
        return partial[0]
    names = ", ".join(m["display_name"] for m in (partial or members))
    if partial:
        raise ServiceError(f"'{who}' matches several members: {names}")
    raise ServiceError(f"No member matches '{who}'. Members: {names}")


def _num(value: Any) -> float | int:
    return service.as_number(Decimal(str(value)))


def _summarize_group(detail: dict[str, Any]) -> dict[str, Any]:
    names = {m["id"]: m["display_name"] for m in detail["members"]}
    return {
        "group_id": detail["group"]["id"],
        "name": detail["group"]["name"],
        "currency": detail["group"]["currency"],
        "you_are": names[detail["me"]["id"]],
        "members": [
            {
                "member_id": m["id"],
                "name": m["display_name"],
                "email": m.get("email"),
                "has_account": bool(m.get("user_id")),
                "balance": m["balance"],
            }
            for m in detail["members"]
        ],
        "balance_note": "Positive balance = is owed money; negative = owes money.",
        "suggested_payments": [
            {"from": names[t["from_member"]], "to": names[t["to_member"]], "amount": t["amount"]}
            for t in detail["suggested_payments"]
        ],
    }


def _describe_expense(expense: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    return {
        "expense_id": expense["id"],
        "date": expense["expense_date"],
        "description": expense["description"],
        "amount": _num(expense["amount"]),
        "paid_by": names.get(expense["paid_by"], expense["paid_by"]),
        "category": expense.get("category"),
        "split_type": expense.get("split_type"),
        "split": {names.get(s["member_id"], s["member_id"]): _num(s["amount"]) for s in expense.get("expense_splits") or []},
        "notes": expense.get("notes"),
    }


# ---------------------------------------------------------------- tools


@tool
async def list_groups(ctx: Context) -> dict[str, Any]:
    """List the user's groups with their currency and the user's balance in each
    (positive = others owe the user, negative = the user owes)."""
    user = await _user(ctx)
    groups = await service.list_groups(user)
    return {
        "groups": [
            {"group_id": g["id"], "name": g["name"], "currency": g["currency"], "my_balance": g["my_balance"]}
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
        currency: 3-letter ISO currency code (default CLP).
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
        amount: total amount in the group's currency.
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
    return {"saved": True, "group": g["name"], "currency": g["currency"], **_describe_expense(expense, names)}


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
    return {"group": g["name"], "currency": g["currency"], "expenses": [_describe_expense(e, names) for e in expenses]}


@tool
async def update_expense(
    expense_id: str,
    ctx: Context,
    description: str | None = None,
    amount: float | None = None,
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
    return {"deleted": True, "description": expense["description"], "amount": _num(expense["amount"])}


@tool
async def record_payment(
    group: str,
    from_person: str,
    to_person: str,
    amount: float,
    ctx: Context,
    date: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Record that one member paid another back (settling a debt).

    Args:
        group: group name or id.
        from_person: who paid (name or "me").
        to_person: who received the money (name or "me").
        amount: amount paid.
        date: YYYY-MM-DD, default today.
        notes: optional.
    """
    user = await _user(ctx)
    g = await _find_group(user, group)
    detail = await service.group_detail(user, g["id"])
    members, me_id = detail["members"], detail["me"]["id"]
    payer = _find_member(members, from_person, me_id)
    receiver = _find_member(members, to_person, me_id)
    row = await service.create_settlement(user, g["id"], payer["id"], receiver["id"], amount, date, notes)
    return {
        "saved": True,
        "payment_id": row["id"],
        "from": payer["display_name"],
        "to": receiver["display_name"],
        "amount": _num(row["amount"]),
        "currency": g["currency"],
    }


# ---------------------------------------------------------------- ASGI app

mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def require_token(app):
    """Authenticate every MCP request against the database (no caching, so a revoked or
    expired token stops working immediately) and hand the user to the tools via scope state."""

    async def wrapped(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        try:
            user = await auth.user_from_api_token(auth.bearer(headers.get("authorization")))
        except DBError as exc:
            response = JSONResponse({"error": "database_error", "detail": exc.message}, status_code=502)
            return await response(scope, receive, send)
        except auth.AuthError as exc:
            response = JSONResponse(
                {"error": "unauthorized", "detail": str(exc)},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="dividewise"'},
            )
            return await response(scope, receive, send)
        scope.setdefault("state", {})[_STATE_KEY] = user
        return await app(scope, receive, send)

    return wrapped


protected_mcp_app = require_token(mcp_app)
