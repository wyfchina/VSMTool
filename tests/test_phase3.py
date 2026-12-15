"""VSMTool Phase 3（VSM 4.0 信息流图、精益扩展图元/指标/校验、韧性扰动分析）回归测试。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.kpi_engine import calculate_vsm_kpis
from backend.resilience_engine import run_resilience_analysis
from backend.schemas import (
    DisruptionSpec,
    ResilienceRequest,
    Vsm4Attribute,
    Vsm4Lane,
    Vsm4LaneGroup,
    Vsm4Link,
    VsmGraph,
)
from backend.seed import build_as_is_graph, build_to_be_graph
from backend.vsm4_engine import sync_and_score_vsm4


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_phase3.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_lean_nodes_epei_flow_grade_and_validator():
    data = build_to_be_graph()
    # 加入 4 类新精益图元：外部运输节点（连入物料流）+ KAIZEN + OXOX + 批注（不计入物料流）
    data["nodes"].extend(
        [
            {
                "id": "trans-1",
                "type": "transport_node",
                "position": {"x": 200, "y": 250},
                "data": {"label": "牛奶线外部取货", "transitDays": 0.5, "tripsPerDay": 2},
            },
            {
                "id": "hj-1",
                "type": "heijunka",
                "position": {"x": 1600, "y": 220},
                "data": {"label": "OXOX 均衡盒", "intervalText": "每 2 小时"},
            },
            {
                "id": "kz-1",
                "type": "kaizen",
                "position": {"x": 760, "y": 240},
                "data": {"label": "换型缩短至10分钟", "priority": "高"},
            },
            {
                "id": "cmt-1",
                "type": "comment",
                "position": {"x": 400, "y": 140},
                "data": {"label": "现场目视化看板提示", "text": "减少纸质流转"},
            },
        ]
    )
    data["edges"].append(
        {
            "id": "e-trans-test",
            "source": "sup-1",
            "target": "trans-1",
            "type": "vsmEdge",
            "data": {"flowKind": "transport", "label": "干线运输"},
        }
    )
    # 故意把 sm-1 的安全库存调到超过 maxCapacity，触发校验告警
    for n in data["nodes"]:
        if n["id"] == "sm-1":
            n["data"]["safetyStock"] = 999

    graph = VsmGraph.model_validate(data)
    kpis = calculate_vsm_kpis(graph, 400.0, 28800.0)

    assert kpis.static_flow_grade > 1.0
    assert all(m.epei_days > 0 for m in kpis.process_metrics)
    # 运输节点应计入对应分支 NVA 时间线，而 KAIZEN/OXOX/批注不进入任何时序
    all_stream_segs = [s for st in kpis.stream_timelines for s in st.segments]
    assert len(kpis.stream_timelines) == 2
    assert any(s.id == "trans-1" and s.kind == "nva" for s in all_stream_segs)
    assert all(s.id not in {"hj-1", "kz-1", "cmt-1"} for s in all_stream_segs)
    assert any(w.code == "supermarket_limit_conflict" for w in kpis.warnings)


def test_vsm4_sync_scoring_and_api(client: TestClient):
    health = client.get("/api/health").json()
    assert health["phase"] == "3"

    proj = client.get("/api/projects").json()[0]
    alt_as_is = proj["alternatives"][0]["id"]
    alt_to_be = proj["alternatives"][1]["id"]

    r_as = client.get(f"/api/alternatives/{alt_as_is}/vsm4")
    r_to = client.get(f"/api/alternatives/{alt_to_be}/vsm4")
    assert r_as.status_code == 200
    assert r_to.status_code == 200

    as_data = r_as.json()
    to_data = r_to.json()

    # 现状图存在纸张/人工模拟浪费，数字化成熟度应明显低于未来图
    assert as_data["summary"]["analog_waste_count"] > 0
    assert to_data["summary"]["digital_maturity_pct"] > as_data["summary"]["digital_maturity_pct"]
    assert len(as_data["model"]["lanes"]) == 8
    assert len(as_data["model"]["columns"]) >= 8

    # 修改并保存：把现状图所有指标改为数字采集 + 清除纸张模拟介质，成熟度应上升
    model = as_data["model"]
    for col in model["columns"]:
        for attr in col["attributes"]:
            attr["recording_type"] = "d"
    model["links"] = [lk for lk in model["links"] if lk["lane_id"] != "lane-paper"]
    put_resp = client.put(f"/api/alternatives/{alt_as_is}/vsm4", json=model)
    assert put_resp.status_code == 200
    assert put_resp.json()["summary"]["digital_maturity_pct"] > as_data["summary"]["digital_maturity_pct"]


def test_resilience_disruptions_and_api(client: TestClient):
    as_is = VsmGraph.model_validate(build_as_is_graph())
    to_be = VsmGraph.model_validate(build_to_be_graph())

    # 直接引擎测试：供应商断供 4 天 & 瓶颈宕机 2 天 & 需求激增 +40% & 运输延迟
    for dtype in ("supplier_outage", "machine_breakdown", "demand_surge", "transport_delay"):
        req = ResilienceRequest(
            name=f"测试-{dtype}",
            disruption=DisruptionSpec(disruption_type=dtype, start_day=4.0, duration_days=3.0, severity=1.0),
            sim_days=18.0,
            warmup_days=2.0,
            replications=2,
            base_seed=42,
        )
        res = run_resilience_analysis(to_be, 400.0, 28800.0, req)
        assert 0.0 <= res.resilience_score <= 100.0
        assert res.risk_level in {"低风险", "中风险", "高风险"}
        assert len(res.recovery_series) >= 18

    # 瓶颈设备连续宕机 3 天应造成明显的产出损失与恢复窗口
    bd_req = ResilienceRequest(
        name="焊接宕机3天",
        disruption=DisruptionSpec(
            disruption_type="machine_breakdown",
            target_node_id="proc-weld",
            start_day=4.0,
            duration_days=3.0,
            severity=1.0,
        ),
        sim_days=20.0,
        warmup_days=2.0,
        replications=2,
    )
    bd_res = run_resilience_analysis(as_is, 400.0, 28800.0, bd_req)
    assert bd_res.disrupted_daily_throughput < bd_res.baseline_daily_throughput
    assert bd_res.total_lost_units > 0

    # API 持久化
    proj = client.get("/api/projects").json()[0]
    alt_id = proj["alternatives"][1]["id"]
    post_res = client.post(
        f"/api/alternatives/{alt_id}/resilience",
        json={
            "name": "API 供应商断供 3 天",
            "disruption": {
                "disruption_type": "supplier_outage",
                "start_day": 4.0,
                "duration_days": 3.0,
                "severity": 1.0,
            },
            "sim_days": 18.0,
            "warmup_days": 2.0,
            "replications": 2,
        },
    )
    assert post_res.status_code == 201
    sc_id = post_res.json()["id"]

    listed = client.get(f"/api/alternatives/{alt_id}/resilience")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert client.delete(f"/api/resilience/{sc_id}").status_code == 204


def test_vsm4_engine_pure():
    g = VsmGraph.model_validate(build_as_is_graph())
    out = sync_and_score_vsm4("alt-1", g, 400.0, None, is_main_baseline=True)
    assert out.summary.total_kpis > 0
    assert len(out.summary.risk_findings) >= 1


def test_vsm4_p0_alignment(client: TestClient):
    # 1. 验证 assembly_process / lead_process / fifo_lane 准确同步进 VSM 4.0 列结构
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "lp1", "type": "lead_process", "position": {"x": 100, "y": 200}, "data": {"label": "外协热处理", "leadTimeMin": 45}},
                {"id": "fifo1", "type": "fifo_lane", "position": {"x": 260, "y": 200}, "data": {"label": "热后FIFO", "quantity": 25}},
                {"id": "asm1", "type": "assembly_process", "position": {"x": 420, "y": 200}, "data": {"label": "精密总装", "cycleTimeSec": 55, "operators": 3}},
            ],
            "edges": [
                {"id": "e1", "source": "lp1", "target": "fifo1", "data": {"flowKind": "fifo"}},
                {"id": "e2", "source": "fifo1", "target": "asm1", "data": {"flowKind": "push"}},
            ],
        }
    )
    out = sync_and_score_vsm4("alt-p0", g, 400.0, None, is_main_baseline=True)
    col_types = {c.node_id: c.node_type for c in out.model.columns}
    assert col_types == {"lp1": "lead_process", "fifo1": "fifo_lane", "asm1": "assembly_process"}

    # 2. 初始种子中 storage 泳道为 solid、usage 泳道为 dashed
    lane_groups = {ln.id: ln.group for ln in out.model.lanes}
    for lk in out.model.links:
        expected_style = "solid" if lane_groups[lk.lane_id] == "storage" else "dashed"
        assert lk.style == expected_style

    # 3. 修改 actual_value 并同槽添加双向连线（input + output），再次同步不被主图覆写且双向均保留
    model = out.model.model_copy(deep=True)
    asm_col = next(c for c in model.columns if c.node_id == "asm1")
    ct_attr = next(a for a in asm_col.attributes if a.key == "ct")
    ct_attr.actual_value = "现场实测 58s"
    model.links.append(
        Vsm4Link(
            id="bi-in",
            node_id="asm1",
            attr_key="ct",
            lane_id="lane-erp",
            direction="input",
            style="dashed",  # 故意传错 style，验证后端按 storage 规范为 solid
        )
    )
    model.links.append(
        Vsm4Link(
            id="bi-out",
            node_id="asm1",
            attr_key="ct",
            lane_id="lane-erp",
            direction="output",
            style="dashed",
        )
    )
    resynced = sync_and_score_vsm4("alt-p0", g, 400.0, model, is_main_baseline=True)
    asm_col2 = next(c for c in resynced.model.columns if c.node_id == "asm1")
    ct_attr2 = next(a for a in asm_col2.attributes if a.key == "ct")
    assert ct_attr2.actual_value == "现场实测 58s"

    bi_links = [
        lk
        for lk in resynced.model.links
        if lk.node_id == "asm1" and lk.attr_key == "ct" and lk.lane_id == "lane-erp"
    ]
    assert {lk.direction for lk in bi_links} == {"input", "output"}
    assert all(lk.style == "solid" for lk in bi_links)

    # 4. API 持久化往返检验
    proj = client.get("/api/projects").json()[0]
    alt_id = proj["alternatives"][0]["id"]
    cur_v4 = client.get(f"/api/alternatives/{alt_id}/vsm4").json()["model"]
    cur_v4["columns"][0]["attributes"][0]["actual_value"] = "手工固定值 99"
    put_r = client.put(f"/api/alternatives/{alt_id}/vsm4", json=cur_v4)
    assert put_r.status_code == 200
    get_r = client.get(f"/api/alternatives/{alt_id}/vsm4")
    assert get_r.status_code == 200
    assert get_r.json()["model"]["columns"][0]["attributes"][0]["actual_value"] == "手工固定值 99"


def test_vsm4_p1_custom_attrs_groups_and_matrix(client: TestClient):
    proj = client.get("/api/projects").json()[0]
    alt_id = proj["alternatives"][0]["id"]

    init_model = client.get(f"/api/alternatives/{alt_id}/vsm4").json()["model"]
    assert len(init_model["lane_groups"]) == 2
    first_col = init_model["columns"][0]
    first_node_id = first_col["node_id"]

    # 1. P1-5 / P1-6: 编辑人数与班次、新增自定义属性、隐藏第 1 项属性、删除第 2 项属性（验证孤立连线被清理）
    g = VsmGraph.model_validate(build_as_is_graph())
    from backend.schemas import Vsm4DiagramModel

    parsed = Vsm4DiagramModel.model_validate(init_model)
    target_col = next(c for c in parsed.columns if c.node_id == first_node_id)
    target_col.operators = 5
    target_col.shifts = 3
    hidden_attr = target_col.attributes[0]
    hidden_attr.hidden = True
    deleted_attr = target_col.attributes[1]
    target_col.attributes = [hidden_attr, *target_col.attributes[2:]]
    target_col.attributes.insert(
        1,
        Vsm4Attribute(
            key="custom_tool_life",
            label="刀具寿命",
            frequency="h",
            recording_type="d",
            actual_value="500次",
        ),
    )

    # 添加一条挂载到已被删除属性上的孤立连线，以及一条挂载到自定义分组(虚线)上的连线
    custom_grp = Vsm4LaneGroup(id="grp_qms", name="质量体系", color="#fde68a", line_style="dashed")
    custom_lane = Vsm4Lane(
        id="lane_qms_1",
        group="grp_qms",
        name="SPC统计",
        description="工序SPC抽检",
        color="#fde68a",
        is_analog_waste=False,
    )
    parsed.lane_groups.append(custom_grp)
    parsed.lanes.append(custom_lane)
    parsed.links.append(
        Vsm4Link(
            id="orphan_attr_lk",
            node_id=first_node_id,
            attr_key=deleted_attr.key,
            lane_id="lane-paper",
            direction="input",
            style="solid",
        )
    )
    parsed.links.append(
        Vsm4Link(
            id="custom_grp_lk",
            node_id=first_node_id,
            attr_key="custom_tool_life",
            lane_id="lane_qms_1",
            direction="output",
            style="solid",  # 故意传 solid，验证按自定义分组 line_style 规范为 dashed
        )
    )

    # 通过 API 保存并二次 GET 校验
    put_r = client.put(f"/api/alternatives/{alt_id}/vsm4", json=parsed.model_dump())
    assert put_r.status_code == 200
    saved = put_r.json()

    saved_col = next(c for c in saved["model"]["columns"] if c["node_id"] == first_node_id)
    assert saved_col["operators"] == 5
    assert saved_col["shifts"] == 3
    attr_keys = [a["key"] for a in saved_col["attributes"]]
    assert "custom_tool_life" in attr_keys
    assert deleted_attr.key not in attr_keys
    assert saved_col["attributes"][0]["hidden"] is True

    # 隐藏属性不计入 total_kpis，且已删除属性的孤立连线已清理
    assert all(lk["id"] != "orphan_attr_lk" for lk in saved["model"]["links"])
    custom_lk = next(lk for lk in saved["model"]["links"] if lk["id"] == "custom_grp_lk")
    assert custom_lk["style"] == "dashed"
    assert any(grp["id"] == "grp_qms" for grp in saved["model"]["lane_groups"])

    # 同步检查主画布重新同步仍保留这些修改
    resynced = sync_and_score_vsm4(alt_id, g, 400.0, Vsm4DiagramModel.model_validate(saved["model"]))
    re_col = next(c for c in resynced.model.columns if c.node_id == first_node_id)
    assert re_col.shifts == 3
    assert [a.key for a in re_col.attributes] == attr_keys


def test_vsm4_p2_coord_sorting_and_metadata(client: TestClient):
    # 1. 包含未连线孤立工序 + 有意打乱列表顺序验证按 (X, Y) 坐标排序且全部同步
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "p_right", "type": "process", "position": {"x": 600, "y": 200}, "data": {"label": "后道包装"}},
                {"id": "p_orphan", "type": "process", "position": {"x": 300, "y": 420}, "data": {"label": "孤立备用工位"}},
                {"id": "p_left", "type": "inventory", "position": {"x": 100, "y": 200}, "data": {"label": "原料库", "quantity": 50}},
            ],
            "edges": [
                {"id": "e1", "source": "p_left", "target": "p_right", "data": {"flowKind": "push"}},
            ],
        }
    )
    out = sync_and_score_vsm4("alt-p2", g, 400.0, None, is_main_baseline=True)
    assert [c.node_id for c in out.model.columns] == ["p_left", "p_orphan", "p_right"]

    # 2. connector_shape / label_en / link.description 持久化往返
    model = out.model.model_copy(deep=True)
    model.lane_groups[0].connector_shape = "diamond"
    model.lane_groups[1].connector_shape = "square"
    model.columns[1].attributes[0].label_en = "Cycle Time"
    model.links.append(
        Vsm4Link(
            id="lk-desc-test",
            node_id="p_orphan",
            attr_key=model.columns[1].attributes[0].key,
            lane_id="lane-erp",
            direction="input",
            style="solid",
            description="MES 自动派单直连",
        )
    )

    tmp_r = client.post(
        "/api/projects",
        json={
            "name": "P2测试项目",
            "customer_demand_per_day": 400,
            "available_time_sec_per_day": 28800,
        },
    )
    assert tmp_r.status_code == 201
    alt_id = tmp_r.json()["alternatives"][0]["id"]
    upd_r = client.put(f"/api/alternatives/{alt_id}", json={"graph": g.model_dump()})
    assert upd_r.status_code == 200

    put_r = client.put(f"/api/alternatives/{alt_id}/vsm4", json=model.model_dump())
    assert put_r.status_code == 200
    body = put_r.json()["model"]
    assert [c["node_id"] for c in body["columns"]] == ["p_left", "p_orphan", "p_right"]
    assert body["lane_groups"][0]["connector_shape"] == "diamond"
    assert body["lane_groups"][1]["connector_shape"] == "square"
    orphan_col = next(c for c in body["columns"] if c["node_id"] == "p_orphan")
    assert orphan_col["attributes"][0]["label_en"] == "Cycle Time"
    lk = next(x for x in body["links"] if x["id"] == "lk-desc-test")
    assert lk["description"] == "MES 自动派单直连"

    get_r = client.get(f"/api/alternatives/{alt_id}/vsm4")
    assert get_r.status_code == 200
    get_body = get_r.json()["model"]
    assert get_body["lane_groups"][0]["connector_shape"] == "diamond"
    assert next(x for x in get_body["links"] if x["id"] == "lk-desc-test")["description"] == "MES 自动派单直连"
