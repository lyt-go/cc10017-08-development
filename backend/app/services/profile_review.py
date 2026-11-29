"""剖面送审受理服务。

剖面提交审核时关联区段移交单，本模块按以下规则计算受理结果：

1. 只受理本剖面所属工程、且处理资料仍可复核的测线候选记录；资料不可复核、
   测线已转异常或重新处理的区段进入待核清单，回到物探处理，再次送审时可
   引用新的处理结果。
2. 同一地面区段在已提交/已审核剖面里只能有一份生效解释：既有的生效覆盖
   里程作为覆盖冲突返回，重叠部分不重复受理。
3. 同一批次内相邻区段交叠时，后到的测线（按候选记录登记顺序）优先；交叠
   段明确标注“可引用 / 只可出其余部分 / 需要重新核对”，不会因批量重叠算两遍。
"""
from __future__ import annotations

from typing import Any

from app.services.section_handover import SectionHandoverService
from app.store import store


def _fmt(value: float) -> float:
    """里程按数值返回，去掉浮点尾差，保留三位小数。"""
    return round(float(value), 3)


def subtract_intervals(
    interval: tuple[float, float],
    blockers: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """从一个闭区间中扣除全部 blocker 区间，返回剩余的不重叠区间列表。"""
    pieces: list[tuple[float, float]] = [interval]
    for b_start, b_end in sorted(blockers):
        remaining: list[tuple[float, float]] = []
        for p_start, p_end in pieces:
            if b_end <= p_start or b_start >= p_end:
                remaining.append((p_start, p_end))
                continue
            if b_start <= p_start and b_end >= p_end:
                continue  # 整段被既有生效解释覆盖
            if b_start > p_start:
                remaining.append((p_start, min(b_start, p_end)))
            if b_end < p_end:
                remaining.append((max(b_end, p_start), p_end))
        pieces = remaining
    return pieces


def merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [list(ordered[0])]
    for start, end in ordered[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(s, e) for s, e in merged]


def _line_recheckable(candidate: dict[str, Any]) -> tuple[bool, str]:
    """核对候选记录背后的处理资料是否仍可复核（重新处理后以测线最新状态为准）。"""
    line_no = str(candidate.get("测线编号", ""))
    line = next(
        (r for r in store.rows("seismic_survey") if r.get("测线编号") == line_no),
        None,
    )
    if line is None:
        return False, f"测线{line_no}已不存在，处理资料无法复核"
    if line.get("status") == "异常测线":
        return False, f"测线{line_no}已转为异常测线，区段回到物探处理后重新送审"
    if str(line.get("资料可复核", "")).strip() == "否":
        return False, f"测线{line_no}处理资料已不可复核，需重新处理"
    if str(candidate.get("资料可复核", "")).strip() == "否":
        return False, f"测线{line_no}移交时资料已不可复核，需重新处理"
    return True, ""


def _blocked_coverage(profile_id: int, project_no: str) -> list[tuple[float, float]]:
    """收集同项目其他已提交/已审核剖面已经生效的覆盖里程（同地面区段只一份解释）。"""
    blocked: list[tuple[float, float]] = []
    for profile in store.rows("profile_section"):
        if int(profile.get("id", 0)) == profile_id:
            continue
        if profile.get("所属项目") != project_no:
            continue
        if profile.get("status") not in ("已提交", "已审核"):
            continue
        blocked.extend(tuple(x) for x in profile.get("生效覆盖里程", []))
    return merge_intervals(blocked)


def submit_profile_for_review(
    profile_id: int,
    handover_ids: list[int],
    remark: str = "",
) -> dict[str, Any]:
    profile = store.find("profile_section", profile_id)
    if profile is None:
        return {"ok": False, "message": f"剖面资料 {profile_id} 不存在或已归档"}
    project_no = str(profile.get("所属项目", "")).strip()

    handover_service = SectionHandoverService()
    candidates_all = {
        int(row["id"]): row for row in handover_service.active_candidates(project_no)
    }

    missing: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    for raw_id in handover_ids or []:
        try:
            hid = int(raw_id)
        except (TypeError, ValueError):
            missing.append({"移交单id": raw_id, "原因": "移交单编号无效"})
            continue
        candidate = candidates_all.get(hid)
        if candidate is None:
            missing.append({
                "移交单id": hid,
                "原因": "区段移交单不存在、已退回或不属于本剖面所属工程",
            })
            continue
        candidates.append(candidate)

    if not candidates and not missing:
        return {"ok": False, "message": "送审至少需要关联一张区段移交单"}

    # 按候选记录登记顺序（先到/后到）处理，后到测线在交叠段优先
    candidates.sort(key=lambda row: int(row["id"]))

    pending_recheck: list[dict[str, Any]] = []
    passed: list[dict[str, Any]] = []
    for candidate in candidates:
        ok, reason = _line_recheckable(candidate)
        if not ok:
            pending_recheck.append({
                "移交单id": candidate["id"],
                "测线编号": candidate.get("测线编号"),
                "起始里程(m)": candidate.get("起始里程(m)"),
                "终止里程(m)": candidate.get("终止里程(m)"),
                "有效半径(m)": candidate.get("有效半径(m)"),
                "处理资料": candidate.get("处理资料"),
                "原因": reason,
                "处置": "需要重新核对：回到物探处理，重新处理后再次送审可引用新结果",
            })
        else:
            passed.append(candidate)

    blockers = _blocked_coverage(profile_id, project_no)
    covered: list[tuple[float, float]] = []
    accepted: list[dict[str, Any]] = []
    coverage_conflicts: list[dict[str, Any]] = []

    for candidate in passed:
        start = float(candidate["起始里程(m)"])
        end = float(candidate["终止里程(m)"])
        line_no = candidate.get("测线编号")
        radius = candidate.get("有效半径(m)")

        # 同批次交叠：后到测线覆盖先到测线，交叠段由后到者解释，不重复计算
        overlaps = [
            (max(start, c_start), min(end, c_end))
            for c_start, c_end in covered
            if c_end > start and c_start < end
        ]
        own_pieces = subtract_intervals((start, end), covered)

        # 既有生效剖面覆盖：同一地面区段只能有一份生效解释
        conflict_pieces = [
            (max(start, b_start), min(end, b_end))
            for b_start, b_end in blockers
            if b_end > start and b_start < end
        ]
        accept_pieces = subtract_intervals(
            (start, end), merge_intervals(covered + blockers),
        )

        if overlaps:
            coverage_conflicts.append({
                "移交单id": candidate["id"],
                "测线编号": line_no,
                "交叠里程": [
                    {"起始里程(m)": _fmt(s), "终止里程(m)": _fmt(e)}
                    for s, e in merge_intervals(overlaps)
                ],
                "处置": "可引用：后到测线优先，交叠段以本测线更正后的有效半径为准，不重复计算",
                "有效半径(m)": radius,
            })
            # 被后到者覆盖的先到记录：交叠段只能出其余部分，给出明确提示
            for older in accepted:
                clipped = [
                    (max(float(older["起始里程(m)"]), s),
                     min(float(older["终止里程(m)"]), e))
                    for s, e in overlaps
                ]
                clipped = [x for x in clipped if x[1] > x[0]]
                if clipped:
                    coverage_conflicts.append({
                        "移交单id": older["移交单id"],
                        "测线编号": older["测线编号"],
                        "交叠里程": [
                            {"起始里程(m)": _fmt(s), "终止里程(m)": _fmt(e)}
                            for s, e in merge_intervals(clipped)
                        ],
                        "处置": "只可出其余部分：交叠段由后到测线解释，本段不得重复引用",
                        "有效半径(m)": older["有效半径(m)"],
                    })

        if conflict_pieces:
            coverage_conflicts.append({
                "移交单id": candidate["id"],
                "测线编号": line_no,
                "交叠里程": [
                    {"起始里程(m)": _fmt(s), "终止里程(m)": _fmt(e)}
                    for s, e in merge_intervals(conflict_pieces)
                ],
                "处置": "需要重新核对：该里程在已提交剖面已有生效解释，本次不受理，不能算两遍",
                "有效半径(m)": radius,
            })

        accepted_mileage = [
            {"起始里程(m)": _fmt(s), "终止里程(m)": _fmt(e)}
            for s, e in accept_pieces
        ]
        accepted.append({
            "移交单id": candidate["id"],
            "测线编号": line_no,
            "起始里程(m)": _fmt(start),
            "终止里程(m)": _fmt(end),
            "有效半径(m)": radius,
            "可受理里程": accepted_mileage,
            "处理资料": candidate.get("处理资料"),
            "资料可复核": candidate.get("资料可复核"),
        })
        if own_pieces:
            covered.extend(own_pieces)
            covered = merge_intervals(covered)

    accepted_mileage_total = merge_intervals(
        [
            (float(seg["起始里程(m)"]), float(seg["终止里程(m)"]))
            for item in accepted for seg in item["可受理里程"]
        ]
    )

    # 待核区段若与可受理区段交叠，也要明确交叠段需要重新核对
    for pending in list(pending_recheck):
        p_start = float(pending["起始里程(m)"])
        p_end = float(pending["终止里程(m)"])
        overlap = [
            (max(p_start, a), min(p_end, b)) for a, b in accepted_mileage_total
            if b > p_start and a < p_end
        ]
        if overlap:
            coverage_conflicts.append({
                "移交单id": pending["移交单id"],
                "测线编号": pending["测线编号"],
                "交叠里程": [
                    {"起始里程(m)": _fmt(s), "终止里程(m)": _fmt(e)}
                    for s, e in merge_intervals(overlap)
                ],
                "处置": "需要重新核对：资料已不可复核，交叠段暂不受理，待物探重新处理后再引用",
                "有效半径(m)": pending["有效半径(m)"],
            })

    ok = bool(accepted_mileage_total)
    if ok:
        profile["status"] = "已提交"
        profile["pending"] = True
        profile["abnormal"] = False
        profile["关联移交单"] = [candidate["id"] for candidate in candidates]
        profile["生效覆盖里程"] = accepted_mileage_total
        if remark:
            profile["送审备注"] = remark
        message = "剖面已提交审核，可受理里程与覆盖冲突见响应明细"
    else:
        message = "本次没有可受理里程，剖面未提交，待核区段回到物探处理后重新送审"

    return {
        "ok": ok,
        "message": message,
        "剖面id": profile_id,
        "剖面编号": profile.get("剖面编号"),
        "所属项目": project_no,
        "可受理里程": [
            {"起始里程(m)": _fmt(s), "终止里程(m)": _fmt(e)}
            for s, e in accepted_mileage_total
        ],
        "可受理里程总长(m)": _fmt(sum(e - s for s, e in accepted_mileage_total)),
        "受理明细": accepted,
        "覆盖冲突": coverage_conflicts,
        "待核清单": pending_recheck,
        "无效移交单": missing,
    }
