"""区段移交单领域服务。

物探测线处理完成后，由物探处理侧批量移交给剖面编绘侧。每张移交单对应一条
测线贡献的一个地面区段，携带测线起止里程与有效半径，作为剖面送审的候选记录。

业务约束：
- 只有本剖面所属工程的正式测线（状态为“已处理”）可纳入；备注里提到的其他
  工程测线只作参照，登记阶段直接拒收。
- 同一移交批次内重复提交同一张区段移交单（同批次同测线）只写入一批候选记录。
- 后到测线更正有效半径走“更正半径”动作，并同步回写测线，保证复核口径一致。
- “退回物探”使候选记录退出可引用集合，待物探重新处理后再次移交/送审。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 只有“已处理”的正式测线才能纳入批量移交
REVIEWABLE_LINE_STATUS = "已处理"


class SectionHandoverService(BaseModuleService):
    MODULE = "section_handover"
    ENTITY = "区段移交单"
    LIST_FIELDS = [
        "移交批次", "所属项目", "测线编号", "起始里程(m)", "终止里程(m)",
        "有效半径(m)", "处理人", "移交时间", "处理资料", "资料可复核", "备注说明",
    ]
    REQUIRED_FIELDS = ["所属项目", "测线编号", "起始里程(m)", "终止里程(m)"]
    STATUS_ORDER = ["待引用", "已更正", "已退回"]
    ACTION_RULES = {"更正半径": "已更正", "退回物探": "已退回"}
    NEGATIVE_ACTIONS = ["退回物探"]

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------
    @staticmethod
    def to_float(value: Any) -> float | None:
        try:
            text = str(value).strip()
            if not text:
                return None
            return float(text)
        except (TypeError, ValueError):
            return None

    def _find_line(self, line_no: str) -> dict[str, Any] | None:
        for row in store.rows("seismic_survey"):
            if str(row.get("测线编号", "")).strip() == str(line_no).strip():
                return row
        return None

    def _next_batch_no(self) -> str:
        nums: list[int] = []
        for row in store.rows(self.MODULE):
            text = str(row.get("移交批次", ""))
            if text.startswith("YD-") and text.split("-")[-1].isdigit():
                nums.append(int(text.split("-")[-1]))
        return f"YD-{max(nums, default=0) + 1:04d}"

    # ------------------------------------------------------------------
    # 批量移交
    # ------------------------------------------------------------------
    def batch_handover(self, payload: dict[str, Any]) -> dict[str, Any]:
        project_no = str(payload.get("所属项目") or "").strip()
        operator = str(payload.get("移交人") or payload.get("处理人") or "").strip()
        handover_time = str(payload.get("移交时间") or "").strip()
        remark = str(payload.get("备注说明") or "").strip()
        batch_no = str(payload.get("移交批次") or "").strip() or self._next_batch_no()
        segments = payload.get("区段列表")

        empty_result: dict[str, Any] = {
            "ok": False, "移交批次": batch_no, "写入": [], "重复": [], "拒收": [],
        }
        if not project_no:
            return {**empty_result, "message": "缺少所属项目，无法批量移交"}
        if not isinstance(segments, list) or not segments:
            return {**empty_result, "message": "区段列表为空，无法批量移交"}
        project = next(
            (p for p in store.rows("project_register") if p.get("项目编号") == project_no),
            None,
        )
        if project is None:
            return {**empty_result, "message": f"所属项目{project_no}不存在"}

        rows = store.rows(self.MODULE)
        written: list[dict[str, Any]] = []
        duplicates: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        for seg in segments:
            line_no = str(seg.get("测线编号", "")).strip()
            start = self.to_float(seg.get("起始里程(m)"))
            end = self.to_float(seg.get("终止里程(m)"))
            line = self._find_line(line_no)

            reason: str | None = None
            if line is None:
                reason = f"测线{line_no}不存在，不能纳入移交"
            elif str(line.get("所属项目", "")).strip() != project_no:
                # 其他工程的测线只留作参照，不写入本工程候选记录
                reason = (
                    f"测线{line_no}不属于本剖面所属工程{project_no}，"
                    "其他工程测线仅留作参照，不予纳入"
                )
            elif line.get("status") != REVIEWABLE_LINE_STATUS:
                reason = (
                    f"测线{line_no}当前状态为“{line.get('status')}”，"
                    f"只有{REVIEWABLE_LINE_STATUS}的正式测线可纳入移交"
                )
            elif start is None or end is None or end <= start:
                reason = "起止里程缺失或终止里程不大于起始里程"
            if reason is not None:
                rejected.append({"测线编号": line_no, "原因": reason})
                continue

            # 幂等：同一批次同一条测线只保留一批候选记录
            existed = next(
                (r for r in rows
                 if r.get("移交批次") == batch_no and r.get("测线编号") == line_no),
                None,
            )
            if existed is not None:
                duplicates.append({
                    "测线编号": line_no,
                    "原因": "同一区段移交单重复提交，只写入一批候选记录",
                    "既有记录id": existed["id"],
                })
                continue

            radius = seg.get("有效半径(m)")
            entry = {
                "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                "移交批次": batch_no,
                "所属项目": project_no,
                "测线编号": line_no,
                "起始里程(m)": start,
                "终止里程(m)": end,
                "有效半径(m)": self.to_float(radius) if radius not in (None, "")
                else self.to_float(line.get("有效半径(m)")),
                "处理人": operator or str(line.get("处理人") or ""),
                "移交时间": handover_time,
                "处理资料": str(line.get("原始数据") or ""),
                "资料可复核": str(line.get("资料可复核") or "是"),
                "备注说明": str(seg.get("备注说明") or remark or ""),
                "来源测线id": line["id"],
                "status": self.STATUS_ORDER[0],
                "pending": True,
                "abnormal": False,
            }
            rows.append(entry)
            written.append(entry)

        parts = [f"批次{batch_no}写入{len(written)}条候选记录"]
        if duplicates:
            parts.append(f"{len(duplicates)}条重复提交未重复写入")
        if rejected:
            parts.append(f"{len(rejected)}条不符合纳入条件被拒收")
        return {
            "ok": bool(written),
            "message": "，".join(parts),
            "移交批次": batch_no,
            "写入": written,
            "重复": duplicates,
            "拒收": rejected,
        }

    # ------------------------------------------------------------------
    # 动作流转：更正半径 / 退回物探
    # ------------------------------------------------------------------
    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.store_find(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "更正半径":
            radius = self.to_float((values or {}).get("有效半径(m)"))
            if radius is None or radius <= 0:
                return None, "更正后的有效半径必须为正数"
            entry["有效半径(m)"] = radius
            # 后到测线更正半径，同步回写测线，保证后续移交与再次送审口径一致
            line = self._find_line(str(entry.get("测线编号", "")))
            if line is not None:
                line["有效半径(m)"] = radius
            note = f"，有效半径更正为{radius:g}m"
        else:
            note = ""

        entry["status"] = target
        entry["pending"] = target == self.STATUS_ORDER[0]
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}{note}"

    def store_find(self, entry_id: int) -> dict[str, Any] | None:
        return self.get_entry(entry_id)

    # ------------------------------------------------------------------
    # 供剖面送审读取的候选集合（已退回的不参与引用）
    # ------------------------------------------------------------------
    def active_candidates(self, project_no: str) -> list[dict[str, Any]]:
        return [
            row for row in self.store_rows()
            if row.get("所属项目") == project_no and row.get("status") != "已退回"
        ]

    def store_rows(self) -> list[dict[str, Any]]:
        return store.rows(self.MODULE)
