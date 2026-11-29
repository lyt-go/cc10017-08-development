"""物探测试领域服务"""
from __future__ import annotations

from app.services.base import BaseModuleService


class SeismicSurveyService(BaseModuleService):
    MODULE = "seismic_survey"
    ENTITY = "物探测线"
    LIST_FIELDS = [
        "测线编号", "所属项目", "测试方法", "测线长度(m)",
        "起始里程(m)", "终止里程(m)", "有效半径(m)", "资料可复核",
        "采集参数", "原始数据", "处理人", "测试日期", "备注说明",
    ]
    REQUIRED_FIELDS = ["测线编号", "所属项目", "测试方法", "测线长度(m)"]
    STATUS_ORDER = ["待采集", "已采集", "已处理", "异常测线"]
    ACTION_RULES = {"上传数据": "已采集", "处理数据": "已处理", "标记异常": "异常测线"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict):
        entry, missing = super().create_entry(values)
        if entry is not None:
            # 新登记测线默认处理资料仍可复核，登记人可显式置为否
            entry.setdefault("资料可复核", "是")
            if not str(entry.get("资料可复核") or "").strip():
                entry["资料可复核"] = "是"
        return entry, missing
