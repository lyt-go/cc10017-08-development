"""区段移交与剖面送审路由。

通用资源路由继续负责 section_handover 的查询/登记/普通动作；本路由只承接
带领域规则的三个动作：批量移交、后到测线更正有效半径、剖面提交审核。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services.profile_review import submit_profile_for_review
from app.services.section_handover import SectionHandoverService

router = APIRouter(prefix="/api", tags=["区段移交与剖面送审"])


class SegmentPayload(BaseModel):
    测线编号: str
    起始里程: float = Field(alias="起始里程(m)")
    终止里程: float = Field(alias="终止里程(m)")
    有效半径: float | None = Field(default=None, alias="有效半径(m)")
    备注说明: str | None = None

    model_config = {"populate_by_name": True}


class BatchHandoverPayload(BaseModel):
    所属项目: str
    移交批次: str | None = None
    移交人: str | None = None
    移交时间: str | None = None
    备注说明: str | None = None
    区段列表: list[SegmentPayload]


class CorrectRadiusPayload(BaseModel):
    有效半径: float = Field(alias="有效半径(m)")
    remark: str | None = None

    model_config = {"populate_by_name": True}


class ProfileReviewPayload(BaseModel):
    handover_ids: list[int] = Field(default_factory=list)
    remark: str | None = None


@router.post("/section_handover/batch", response_model=dict)
def batch_handover(payload: BatchHandoverPayload) -> dict[str, Any]:
    """物探处理 → 剖面编绘：批量登记带起止里程的区段移交单。"""
    service = SectionHandoverService()
    segments = [
        {
            "测线编号": seg.测线编号,
            "起始里程(m)": seg.起始里程,
            "终止里程(m)": seg.终止里程,
            "有效半径(m)": seg.有效半径,
            "备注说明": seg.备注说明,
        }
        for seg in payload.区段列表
    ]
    return service.batch_handover({
        "所属项目": payload.所属项目,
        "移交批次": payload.移交批次,
        "移交人": payload.移交人,
        "移交时间": payload.移交时间,
        "备注说明": payload.备注说明,
        "区段列表": segments,
    })


@router.post("/section_handover/{entry_id}/correct-radius", response_model=ActionResult)
def correct_radius(entry_id: int, payload: CorrectRadiusPayload) -> ActionResult:
    """后到测线更正区段有效半径，并同步回写测线。"""
    service = SectionHandoverService()
    entry, message = service.run_action(
        entry_id, "更正半径", {"有效半径(m)": payload.有效半径},
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/profile_section/{profile_id}/submit-review", response_model=dict)
def submit_review(profile_id: int, payload: ProfileReviewPayload) -> dict[str, Any]:
    """剖面提交审核：关联区段移交单，返回可受理里程、覆盖冲突与待核清单。"""
    return submit_profile_for_review(
        profile_id, payload.handover_ids, payload.remark or "",
    )
