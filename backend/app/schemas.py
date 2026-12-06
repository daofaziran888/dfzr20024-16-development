"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None
    operator: str | None = None
    role: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 经办权限与财务权限分别核对：动作可以携带实际操作人和角色。
    operator: str | None = None
    role: str | None = None
    # 领用确认、核销受理等动作可能需要显式金额。
    amount: float | str | None = None
    values: dict[str, Any] = Field(default_factory=dict)
