"""酸化处置专用路由：可处置页清单与签发前核验。

必须注册在通用资源路由之前：``/api/acid_disposal/eligible`` 中的 ``eligible``
不是整数，若先命中 ``/{module}/{entry_id}`` 会被当成非法 id。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from app.schemas import ActionResult, EntryPayload
from app.services.acid_disposal import AcidDisposalService

router = APIRouter(prefix="/api/acid_disposal", tags=["酸化处置"])
service = AcidDisposalService()


@router.post("", response_model=ActionResult)
def issue_disposal(payload: EntryPayload) -> ActionResult:
    """按已确认的严重酸化检测页签发处置单；重复提交返回原单。"""
    entry, errors = service.create_entry(payload.merged_values())
    if errors:
        return ActionResult(ok=False, message="；".join(errors))
    if entry.get("签发结果") == "复用原单":
        return ActionResult(
            ok=True,
            message=f"该页已有有效酸化处置单 {entry.get('处置单号')}，返回原单（页号：{entry.get('页号清单')}）",
            entry=entry,
        )
    return ActionResult(
        ok=True,
        message=f"酸化处置单 {entry.get('处置单号')} 已签发，页号：{entry.get('页号清单')}",
        entry=entry,
    )


@router.get("/eligible")
def eligible_pages(
    book: str | None = Query(default=None, description="按古籍编号筛选"),
    segment: str | None = Query(default=None, description="按页段筛选"),
):
    """列出可纳入严重酸化处置的已确认检测页（pH < 4.0）。"""
    items = service.eligible_pages(book, segment)
    return {"items": items, "total": len(items)}


@router.get("/standards")
def treatment_standards():
    """处置单可引用的处理标准。"""
    return {"items": service.treatment_standards()}