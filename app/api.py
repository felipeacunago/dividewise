"""REST API used by the web frontend."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth, oauth, service
from .service import User

router = APIRouter(prefix="/api")


async def current_user(request: Request) -> User:
    try:
        return await auth.user_from_iap(request.headers)
    except auth.AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc))


class ProfileIn(BaseModel):
    display_name: str


class GroupIn(BaseModel):
    name: str
    currency: str = "CLP"


class GroupPatch(BaseModel):
    name: str


class MemberIn(BaseModel):
    display_name: str
    email: str | None = None


class ExpenseIn(BaseModel):
    description: str
    amount: float | str
    currency: str | None = None  # default: the group's, or unchanged when editing
    paid_by: str
    participants: list[str] | None = None
    split_type: str = "equal"
    split_values: dict[str, float | str] | None = None
    expense_date: str | None = None
    category: str | None = None
    notes: str | None = None


class SettlementIn(BaseModel):
    from_member: str
    to_member: str
    amount: float | str
    currency: str | None = None
    settled_on: str | None = None
    notes: str | None = None


class TokenIn(BaseModel):
    name: str = Field(default="Claude")
    expires_in_days: int | None = 90


@router.get("/me")
async def me(user: User = Depends(current_user)) -> dict[str, Any]:
    return {"id": user.id, "email": user.email, "display_name": user.name}


@router.patch("/me")
async def patch_me(body: ProfileIn, user: User = Depends(current_user)):
    profile = await service.update_profile(user, body.display_name)
    auth.forget_user(user.id)
    return profile


@router.get("/dashboard")
async def dashboard(offset: int = 0, user: User = Depends(current_user)):
    return await service.dashboard(user, offset)


@router.get("/groups")
async def groups(user: User = Depends(current_user)):
    return await service.list_groups(user)


@router.post("/groups", status_code=201)
async def create_group(body: GroupIn, user: User = Depends(current_user)):
    return await service.create_group(user, body.name, body.currency)


@router.get("/groups/{group_id}")
async def group(group_id: str, user: User = Depends(current_user)):
    return await service.group_detail(user, group_id)


@router.patch("/groups/{group_id}")
async def rename_group(group_id: str, body: GroupPatch, user: User = Depends(current_user)):
    return await service.rename_group(user, group_id, body.name)


@router.delete("/groups/{group_id}", status_code=204)
async def delete_group(group_id: str, user: User = Depends(current_user)):
    await service.delete_group(user, group_id)


@router.post("/groups/{group_id}/members", status_code=201)
async def add_member(group_id: str, body: MemberIn, user: User = Depends(current_user)):
    return await service.add_member(user, group_id, body.display_name, body.email)


@router.delete("/groups/{group_id}/members/{member_id}", status_code=204)
async def remove_member(group_id: str, member_id: str, user: User = Depends(current_user)):
    await service.remove_member(user, group_id, member_id)


@router.get("/groups/{group_id}/expenses")
async def expenses(group_id: str, limit: int = 100, offset: int = 0, user: User = Depends(current_user)):
    return await service.list_expenses(user, group_id, limit, offset)


@router.post("/groups/{group_id}/expenses", status_code=201)
async def create_expense(group_id: str, body: ExpenseIn, user: User = Depends(current_user)):
    return await service.save_expense(user, group_id, **body.model_dump(), source="web")


@router.put("/expenses/{expense_id}")
async def update_expense(expense_id: str, body: ExpenseIn, user: User = Depends(current_user)):
    return await service.update_expense(user, expense_id, **body.model_dump())


@router.delete("/expenses/{expense_id}", status_code=204)
async def delete_expense(expense_id: str, user: User = Depends(current_user)):
    await service.delete_expense(user, expense_id)


@router.get("/groups/{group_id}/settlements")
async def settlements(group_id: str, user: User = Depends(current_user)):
    return await service.list_settlements(user, group_id)


@router.post("/groups/{group_id}/settlements", status_code=201)
async def create_settlement(group_id: str, body: SettlementIn, user: User = Depends(current_user)):
    return await service.create_settlement(user, group_id, **body.model_dump())


@router.delete("/settlements/{settlement_id}", status_code=204)
async def delete_settlement(settlement_id: str, user: User = Depends(current_user)):
    await service.delete_settlement(user, settlement_id)


@router.get("/tokens")
async def tokens(user: User = Depends(current_user)):
    return await service.list_tokens(user)


@router.post("/tokens", status_code=201)
async def create_token(body: TokenIn, user: User = Depends(current_user)):
    return await service.create_token(user, body.name, body.expires_in_days)


@router.delete("/tokens/{token_id}", status_code=204)
async def revoke_token(token_id: str, user: User = Depends(current_user)):
    await service.revoke_token(user, token_id)
    auth.forget_user(user.id)


@router.get("/connections")
async def connections(user: User = Depends(current_user)):
    return await oauth.list_connections(user)


@router.delete("/connections/{client_id}", status_code=204)
async def disconnect(client_id: str, user: User = Depends(current_user)):
    await oauth.disconnect(user, client_id)
