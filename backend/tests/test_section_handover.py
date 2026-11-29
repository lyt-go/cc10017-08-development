"""区段移交单与剖面送审的领域规则端到端测试。

覆盖场景：
1. 同一项目登记两条已处理且可复核的测线（0-45m、40-80m），批量移交；
2. 同一批次相邻区段在40m处交叠，后到测线更正有效半径；
3. 剖面送审返回可受理里程、覆盖冲突（可引用/只可出其余部分/需要重新核对）；
4. 只有本剖面所属工程的正式测线可纳入，其他工程测线仅作参照；
5. 同一地面区段在已提交剖面里只能有一份生效解释，不重复计算；
6. 重复提交同一区段移交单只写入一批候选记录；
7. 不可复核区段回到物探处理，重新处理后再次送审可引用新结果。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.store import store

client = TestClient(app)

# 用例间项目/编号必须唯一，避免已提交剖面的生效覆盖互相污染
_SERIAL = {"n": 0}


def unique_serial(prefix: str) -> str:
    _SERIAL["n"] += 1
    return f"{prefix}-{_SERIAL['n']:03d}"


def _create_project(serial: str) -> str:
    project_no = f"PROJ-HD-{serial}"
    resp = client.post("/api/project_register", json={
        "values": {
            "项目编号": project_no,
            "项目名称": f"区段移交测试项目{serial}",
            "工程地点": "测试地块",
        }
    })
    assert resp.json()["ok"] is True
    return project_no


def _create_processed_line(
    project_no: str, line_no: str, start: float, end: float, radius: float = 10,
) -> dict:
    """登记测线并流转到“已处理”，且处理资料可复核。"""
    resp = client.post("/api/seismic_survey", json={
        "values": {
            "测线编号": line_no,
            "所属项目": project_no,
            "测试方法": "瞬态面波法",
            "测线长度(m)": str(end - start),
            "起始里程(m)": str(start),
            "终止里程(m)": str(end),
            "有效半径(m)": str(radius),
            "资料可复核": "是",
            "原始数据": f"{line_no}.dat",
            "处理人": "陈物探",
        }
    })
    data = resp.json()
    assert data["ok"] is True
    line = data["entry"]
    assert line["资料可复核"] == "是"
    action = client.post(f"/api/seismic_survey/{line['id']}/actions",
                         json={"action": "处理数据"})
    assert action.json()["ok"] is True
    assert action.json()["entry"]["status"] == "已处理"
    return line


def _create_profile(project_no: str, serial: str) -> dict:
    resp = client.post("/api/profile_section", json={
        "values": {
            "剖面编号": f"PM-HD-{serial}",
            "所属项目": project_no,
            "剖面起点": "K0",
            "剖面终点": "K80",
            "编绘人": "剖面组",
        }
    })
    data = resp.json()
    assert data["ok"] is True
    return data["entry"]


def _batch(project_no: str, lines: list[tuple[str, float, float]], batch: str | None = None):
    payload = {
        "所属项目": project_no,
        "移交人": "陈物探",
        "移交时间": "2026-11-28",
        "区段列表": [
            {
                "测线编号": line_no,
                "起始里程(m)": start,
                "终止里程(m)": end,
            }
            for line_no, start, end in lines
        ],
    }
    if batch:
        payload["移交批次"] = batch
    return client.post("/api/section_handover/batch", json=payload)


class TestSectionHandoverWorkflow:
    """完整业务流：登记测线 → 批量移交 → 更正半径 → 送审 → 待核 → 重处理 → 再送审。"""

    def setup_method(self) -> None:
        # 每个用例从干净的移交集合开始，避免其他用例候选记录干扰
        store.rows("section_handover").clear()
        serial = unique_serial("W")
        self.project_no = _create_project(serial)
        self.line1 = _create_processed_line(
            self.project_no, f"WT-{serial}-01", 0, 45, radius=10)
        self.line2 = _create_processed_line(
            self.project_no, f"WT-{serial}-02", 40, 80, radius=10)

    def test_full_flow_handover_correction_and_review(self) -> None:
        # 1) 批量移交两条相邻区段（40m 处交叠）
        resp = _batch(self.project_no, [
            (self.line1["测线编号"], 0, 45),
            (self.line2["测线编号"], 40, 80),
        ])
        data = resp.json()
        assert data["ok"] is True
        assert len(data["写入"]) == 2
        assert data["拒收"] == []
        batch_no = data["移交批次"]
        # 自动批次号必须是 YD-序号 格式，不能出现 None 字符串
        assert batch_no.startswith("YD-") and batch_no.split("-")[-1].isdigit()
        for item in data["写入"]:
            assert "None" not in str(item)
            assert item["处理人"] == "陈物探"
            assert item["处理资料"].endswith(".dat")
        handover_ids = [item["id"] for item in data["写入"]]

        # 2) 重复提交同一批次同一张移交单：只写入一批候选记录
        repeat = _batch(self.project_no, [
            (self.line1["测线编号"], 0, 45),
            (self.line2["测线编号"], 40, 80),
        ], batch=batch_no).json()
        assert repeat["ok"] is False
        assert len(repeat["写入"]) == 0
        assert len(repeat["重复"]) == 2
        assert len(store.rows("section_handover")) == 2

        # 3) 后到测线更正有效半径（10 → 7），同步回写测线
        second_id = max(handover_ids)
        corrected = client.post(
            f"/api/section_handover/{second_id}/correct-radius",
            json={"有效半径(m)": 7},
        ).json()
        assert corrected["ok"] is True
        assert corrected["entry"]["status"] == "已更正"
        assert float(corrected["entry"]["有效半径(m)"]) == 7
        line2_now = store.find("seismic_survey", self.line2["id"])
        assert float(line2_now["有效半径(m)"]) == 7

        # 4) 剖面送审：可受理里程覆盖 0-80，总长 80，交叠段不重复计算
        profile = _create_profile(self.project_no, "W1")
        review = client.post(
            f"/api/profile_section/{profile['id']}/submit-review",
            json={"handover_ids": handover_ids},
        ).json()
        assert review["ok"] is True
        assert review["可受理里程"] == [{"起始里程(m)": 0.0, "终止里程(m)": 80.0}]
        assert review["可受理里程总长(m)"] == 80.0
        assert review["待核清单"] == []

        # 交叠段 40-45：后到测线“可引用”，先到测线“只可出其余部分”
        overlap_conflicts = [c for c in review["覆盖冲突"]
                             if any(s["起始里程(m)"] == 40.0 for s in c["交叠里程"])]
        dispositions = {c["测线编号"]: c["处置"] for c in overlap_conflicts}
        assert "可引用" in dispositions[self.line2["测线编号"]]
        assert "只可出其余部分" in dispositions[self.line1["测线编号"]]
        # 后到测线携带更正后的半径
        later = next(c for c in overlap_conflicts
                     if c["测线编号"] == self.line2["测线编号"])
        assert float(later["有效半径(m)"]) == 7

        # 剖面状态与生效覆盖里程已落库
        profile_now = store.find("profile_section", profile["id"])
        assert profile_now["status"] == "已提交"
        assert profile_now["生效覆盖里程"] == [(0.0, 80.0)]

    def test_unreviewable_section_goes_pending_then_reprocessed(self) -> None:
        handover = _batch(self.project_no, [
            (self.line1["测线编号"], 0, 45),
            (self.line2["测线编号"], 40, 80),
        ]).json()
        ids = [item["id"] for item in handover["写入"]]
        second_line_id = self.line2["id"]

        # 第二条测线转为异常且资料不可复核，区段回到物探处理
        client.post(f"/api/seismic_survey/{second_line_id}/actions",
                    json={"action": "标记异常"})
        line2_now = store.find("seismic_survey", second_line_id)
        line2_now["资料可复核"] = "否"

        profile1 = _create_profile(self.project_no, "W2")
        review1 = client.post(
            f"/api/profile_section/{profile1['id']}/submit-review",
            json={"handover_ids": ids},
        ).json()
        # 只受理第一条 0-45；第二条进入待核清单
        assert review1["ok"] is True
        assert review1["可受理里程"] == [{"起始里程(m)": 0.0, "终止里程(m)": 45.0}]
        assert len(review1["待核清单"]) == 1
        pending = review1["待核清单"][0]
        assert pending["测线编号"] == self.line2["测线编号"]
        assert "需要重新核对" in pending["处置"]
        # 不可复核区段与可受理区段的交叠（40-45）也要给出重新核对提示
        assert any(
            seg["起始里程(m)"] == 40.0 and seg["终止里程(m)"] == 45.0
            for conflict in review1["覆盖冲突"] for seg in conflict["交叠里程"]
        )

        # 物探重新处理：测线恢复“已处理”且资料可复核
        client.post(f"/api/seismic_survey/{second_line_id}/actions",
                    json={"action": "处理数据"})
        line2_reprocessed = store.find("seismic_survey", second_line_id)
        assert line2_reprocessed["status"] == "已处理"
        line2_reprocessed["资料可复核"] = "是"

        profile2 = _create_profile(self.project_no, "W3")
        review2 = client.post(
            f"/api/profile_section/{profile2['id']}/submit-review",
            json={"handover_ids": ids},
        ).json()
        assert review2["待核清单"] == []
        # 重新处理后可引用新结果：本剖面可受理 45-80（0-45 已由前一剖面生效）
        assert review2["可受理里程"] == [{"起始里程(m)": 45.0, "终止里程(m)": 80.0}]


class TestHandoverAdmissionRules:
    """纳入条件、唯一性与幂等规则。"""

    def setup_method(self) -> None:
        store.rows("section_handover").clear()
        self.project_a = _create_project(unique_serial("A"))
        self.project_b = _create_project(unique_serial("B"))
        self.line_a1 = _create_processed_line(
            self.project_a, f"WT-{unique_serial('A1L')}", 0, 45)
        self.line_a2 = _create_processed_line(
            self.project_a, f"WT-{unique_serial('A2L')}", 40, 80)
        self.line_b1 = _create_processed_line(
            self.project_b, f"WT-{unique_serial('B1L')}", 0, 30)

    def test_other_project_line_rejected_reference_only(self) -> None:
        # 备注提到的其他工程测线不能纳入 A 项目移交
        resp = _batch(self.project_a, [
            (self.line_a1["测线编号"], 0, 45),
            (self.line_b1["测线编号"], 0, 30),
        ]).json()
        assert len(resp["写入"]) == 1
        assert resp["写入"][0]["测线编号"] == self.line_a1["测线编号"]
        assert len(resp["拒收"]) == 1
        rejected = resp["拒收"][0]
        assert rejected["测线编号"] == self.line_b1["测线编号"]
        assert "仅留作参照" in rejected["原因"]
        assert all(r["所属项目"] == self.project_a for r in store.rows("section_handover"))

    def test_unprocessed_line_rejected(self) -> None:
        # 新登记但未处理的测线不是正式测线，不能纳入
        raw_line_no = f"WT-{unique_serial('RAW')}"
        resp = client.post("/api/seismic_survey", json={
            "values": {
                "测线编号": raw_line_no, "所属项目": self.project_a,
                "测试方法": "瞬态面波法", "测线长度(m)": "20",
                "起始里程(m)": "80", "终止里程(m)": "100",
            }
        }).json()
        raw_id = resp["entry"]["id"]
        result = _batch(self.project_a, [(raw_line_no, 80, 100)]).json()
        assert result["ok"] is False
        assert result["写入"] == []
        assert "已处理" in result["拒收"][0]["原因"]
        assert store.find("seismic_survey", raw_id)["status"] == "待采集"

    def test_same_ground_segment_single_effective_interpretation(self) -> None:
        # 第一份剖面只送审第一条区段，生效覆盖 0-45
        handover = _batch(self.project_a, [
            (self.line_a1["测线编号"], 0, 45),
            (self.line_a2["测线编号"], 40, 80),
        ]).json()
        ids = [item["id"] for item in handover["写入"]]
        first_id = next(
            item["id"] for item in handover["写入"]
            if item["测线编号"] == self.line_a1["测线编号"]
        )

        first_profile = _create_profile(self.project_a, "S1")
        first_review = client.post(
            f"/api/profile_section/{first_profile['id']}/submit-review",
            json={"handover_ids": [first_id]},
        ).json()
        assert first_review["ok"] is True
        assert first_review["可受理里程"] == [
            {"起始里程(m)": 0.0, "终止里程(m)": 45.0},
        ]

        # 第二个剖面引用两条区段：0-45 已有生效解释不受理，45-80 正常受理
        second_profile = _create_profile(self.project_a, "S2")
        second_review = client.post(
            f"/api/profile_section/{second_profile['id']}/submit-review",
            json={"handover_ids": ids},
        ).json()
        assert second_review["ok"] is True
        assert second_review["可受理里程"] == [
            {"起始里程(m)": 45.0, "终止里程(m)": 80.0},
        ]
        blocked = [c for c in second_review["覆盖冲突"] if "不能算两遍" in c["处置"]]
        assert blocked, "已生效里程必须提示不能重复计算"
        assert any(
            seg["起始里程(m)"] == 0.0 and seg["终止里程(m)"] == 45.0
            for conflict in blocked for seg in conflict["交叠里程"]
        )

        # 第三份剖面再引用第一条区段：全部里程已有生效解释，本次无可受理里程
        third_profile = _create_profile(self.project_a, "S3")
        third_review = client.post(
            f"/api/profile_section/{third_profile['id']}/submit-review",
            json={"handover_ids": [first_id]},
        ).json()
        assert third_review["ok"] is False
        assert third_review["可受理里程"] == []
        assert third_review["可受理里程总长(m)"] == 0
        assert store.find("profile_section", third_profile["id"])["status"] == "待编绘"

    def test_invalid_handover_ids_reported(self) -> None:
        profile = _create_profile(self.project_a, "S4")
        review = client.post(
            f"/api/profile_section/{profile['id']}/submit-review",
            json={"handover_ids": [99998, 99999]},
        ).json()
        assert review["ok"] is False
        assert len(review["无效移交单"]) == 2
        assert "可受理里程" in review
        assert review["可受理里程"] == []
        # 受理失败不改变剖面状态
        assert store.find("profile_section", profile["id"])["status"] == "待编绘"

    def test_returned_handover_not_reviewable_until_rehandover(self) -> None:
        handover = _batch(self.project_a, [
            (self.line_a1["测线编号"], 0, 45),
        ]).json()
        hid = handover["写入"][0]["id"]
        # 退回物探：候选记录退出可引用集合
        client.post(f"/api/section_handover/{hid}/actions", json={"action": "退回物探"})
        profile = _create_profile(self.project_a, "S5")
        review = client.post(
            f"/api/profile_section/{profile['id']}/submit-review",
            json={"handover_ids": [hid]},
        ).json()
        assert review["ok"] is False
        assert review["无效移交单"][0]["移交单id"] == hid

    def test_default_batch_no_without_optional_fields(self) -> None:
        # 不传移交批次/移交人/移交时间，自动编号且不出现 None 字符串
        resp = client.post("/api/section_handover/batch", json={
            "所属项目": self.project_a,
            "区段列表": [{
                "测线编号": self.line_a1["测线编号"],
                "起始里程(m)": 0, "终止里程(m)": 45,
            }],
        }).json()
        assert resp["ok"] is True
        batch_no = resp["移交批次"]
        assert batch_no.startswith("YD-") and batch_no.split("-")[-1].isdigit()
        entry = resp["写入"][0]
        assert "None" not in str(entry)
        assert entry["移交时间"] == ""
        # 处理人缺省回退到测线处理人
        assert entry["处理人"] == "陈物探"

    def test_radius_correction_requires_positive_number(self) -> None:
        handover = _batch(self.project_a, [
            (self.line_a2["测线编号"], 40, 80),
        ]).json()
        hid = handover["写入"][0]["id"]
        resp = client.post(
            f"/api/section_handover/{hid}/correct-radius",
            json={"有效半径(m)": -3},
        ).json()
        assert resp["ok"] is False
        assert "正数" in resp["message"]
        # 未通过校验时半径保持原值
        assert float(store.find("section_handover", hid)["有效半径(m)"]) == 10
