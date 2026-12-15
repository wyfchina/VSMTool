"""SimVSM 对标第一批升级（非增值工序、班次日历、换型矩阵、度量起终点、BOM 倍率、示例模板）回归测试。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph
from backend.sim_engine import run_discrete_simulation


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_batch1.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def _sample_bom_shift_graph(shift_id: str, milling_ct: float = 50.0) -> VsmGraph:
    return VsmGraph.model_validate(
        {
            "nodes": [
                {
                    "id": "gr",
                    "type": "process",
                    "position": {"x": 100, "y": 200},
                    "data": {
                        "label": "收货",
                        "isValueAdding": False,
                        "cycleTimeSec": 20,
                        "measurementPoint": "start",
                    },
                },
                {
                    "id": "mill",
                    "type": "process",
                    "position": {"x": 300, "y": 200},
                    "data": {
                        "label": "铣削",
                        "isValueAdding": True,
                        "cycleTimeSec": milling_ct,
                        "batchSize": 20,
                        "shiftCalendarId": shift_id,
                    },
                },
                {
                    "id": "inv1",
                    "type": "inventory",
                    "position": {"x": 500, "y": 200},
                    "data": {
                        "label": "半成品仓",
                        "quantity": 0,
                        "delayTimeSec": 3600,
                        "measurementPoint": "end",
                    },
                },
                {
                    "id": "asm",
                    "type": "process",
                    "position": {"x": 700, "y": 200},
                    "data": {
                        "label": "装配",
                        "isValueAdding": True,
                        "cycleTimeSec": 90,
                        "bomMultiplier": 2,
                    },
                },
            ],
            "edges": [
                {"id": "e1", "source": "gr", "target": "mill", "data": {"flowKind": "push"}},
                {"id": "e2", "source": "mill", "target": "inv1", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "inv1", "target": "asm", "data": {"flowKind": "push"}},
            ],
        }
    )


def test_non_va_bom_shift_delay_and_measurement_range():
    cals = {"cal-12h": 43200.0, "cal-24h": 86400.0}
    g = _sample_bom_shift_graph("cal-12h", milling_ct=50.0)
    kpi = calculate_vsm_kpis(
        graph=g,
        customer_demand_per_day=864.0,
        available_time_sec_per_day=86400.0,
        shift_calendars=cals,
    )

    # 仅统计度量区间「收货 → 半成品仓」：收货(non-VA 20s) + 半成品仓延期(3600s) 均计入 NVA，VA 仅为铣削 50s
    assert kpi.measurement_range_label == "收货 → 半成品仓"
    assert kpi.total_va_sec == pytest.approx(50.0, rel=1e-3)
    assert kpi.total_nva_sec == pytest.approx(20.0 + 3600.0, rel=1e-3)

    # 装配 bomMultiplier=2 放大上游需求到 1728 件/天；铣削 12h 班次有效节拍 = 43200/1728 = 25s
    mill_pm = next(m for m in kpi.process_metrics if m.node_id == "mill")
    assert mill_pm.bom_multiplier == pytest.approx(2.0)
    assert mill_pm.node_takt_time_sec == pytest.approx(25.0)
    assert mill_pm.exceeds_takt is True
    assert kpi.bottleneck_node_id == "mill"

    # 切到 24h 班次后，节点节拍放宽至 50s，不再超节拍
    kpi_24h = calculate_vsm_kpis(
        graph=_sample_bom_shift_graph("cal-24h", milling_ct=50.0),
        customer_demand_per_day=864.0,
        available_time_sec_per_day=86400.0,
        shift_calendars=cals,
    )
    mill_24 = next(m for m in kpi_24h.process_metrics if m.node_id == "mill")
    assert mill_24.exceeds_takt is False


def test_setup_matrix_kpi_and_des():
    prods = [
        ProductOut(id="p1", project_id="pr", name="A", sku_code="A", daily_demand=200, mix_ratio=0.5),
        ProductOut(id="p2", project_id="pr", name="B", sku_code="B", daily_demand=200, mix_ratio=0.5),
    ]
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {
                    "id": "m1",
                    "type": "process",
                    "position": {"x": 100, "y": 100},
                    "data": {
                        "label": "混线加工",
                        "cycleTimeSec": 20,
                        "batchSize": 10,
                        "setupMode": "matrix",
                        "setupMatrix": {"A": {"B": 120}, "B": {"A": 240}},
                        "measurementPoint": "start",
                    },
                },
                {
                    "id": "b1",
                    "type": "inventory",
                    "position": {"x": 300, "y": 100},
                    "data": {"label": "成品仓", "quantity": 50, "measurementPoint": "end"},
                },
            ],
            "edges": [{"id": "e1", "source": "m1", "target": "b1", "data": {"flowKind": "push"}}],
        }
    )
    kpi = calculate_vsm_kpis(g, 400.0, 28800.0, products=prods)
    assert kpi.process_metrics[0].changeover_time_sec == pytest.approx(180.0)

    sim = run_discrete_simulation(
        graph=g,
        customer_demand_per_day=400.0,
        available_time_sec_per_day=28800.0,
        config=SimulationConfigIn(sim_days=6, warmup_days=1, replications=2, base_seed=7),
        products=prods,
    )
    assert sim.process_metrics[0].changeover_pct > 0.0
    assert sim.avg_lead_time_days >= 0.0


def test_unpaired_measurement_warning():
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {
                    "id": "n1",
                    "type": "process",
                    "position": {"x": 0, "y": 0},
                    "data": {"label": "P1", "cycleTimeSec": 30, "measurementPoint": "start"},
                },
                {
                    "id": "c1",
                    "type": "customer",
                    "position": {"x": 200, "y": 0},
                    "data": {"label": "Cust"},
                },
            ],
            "edges": [{"id": "e1", "source": "n1", "target": "c1", "data": {"flowKind": "push"}}],
        }
    )
    kpi = calculate_vsm_kpis(g, 400.0, 28800.0)
    assert any(w.code == "measurement_point_incomplete" for w in kpi.warnings)


def test_api_shift_update_and_simvsm_example_template(client: TestClient):
    resp = client.post("/api/projects/template/simvsm-example")
    assert resp.status_code == 201
    proj = resp.json()
    assert len(proj["alternatives"]) == 3
    assert len(proj["shift_calendars"]) == 2
    assert len(proj["products"]) == 3

    base_alt_id = proj["alternatives"][0]["id"]
    kpi_resp = client.get(f"/api/alternatives/{base_alt_id}/kpis")
    assert kpi_resp.status_code == 200
    kpi = kpi_resp.json()
    assert kpi["measurement_range_label"] is not None
    assert "铣削" in (kpi["bottleneck_label"] or "")

    # 更新班次日历并验证工间休息扣除生效
    cal_id = proj["shift_calendars"][0]["id"]
    put_resp = client.put(
        f"/api/shift-calendars/{cal_id}",
        json={
            "name": "调整后单班",
            "workdays_per_week": 6,
            "active_days": [1, 2, 3, 4, 5, 6],
            "shifts": [{"start_hour": 6.0, "end_hour": 18.0, "pause_minutes": 60.0}],
        },
    )
    assert put_resp.status_code == 200
    updated_cal = put_resp.json()
    assert updated_cal["daily_working_sec"] == pytest.approx(39600.0)


def test_asymmetric_edge_bom_multiplier_convergence():
    """验证多支路汇入合流工序时，连线级 bomMultiplier 各自独立逆向传播且均衡率不超过 100%。"""
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "sup-a", "type": "supplier", "position": {"x": 0, "y": 0}, "data": {"label": "SUP-A"}},
                {"id": "sup-b", "type": "supplier", "position": {"x": 0, "y": 200}, "data": {"label": "SUP-B"}},
                {"id": "i0-a", "type": "inventory", "position": {"x": 120, "y": 0}, "data": {"label": "I0-A", "quantity": 3000}},
                {"id": "i0-b", "type": "inventory", "position": {"x": 120, "y": 200}, "data": {"label": "I0-B", "quantity": 1500}},
                {
                    "id": "p1",
                    "type": "process",
                    "position": {"x": 240, "y": 0},
                    "data": {"label": "P1 壳体", "cycleTimeSec": 65, "bomMultiplier": 1, "uptimePct": 90, "batchSize": 250, "changeoverTimeSec": 1440},
                },
                {
                    "id": "p2",
                    "type": "process",
                    "position": {"x": 240, "y": 200},
                    "data": {"label": "P2 阀芯", "cycleTimeSec": 55, "bomMultiplier": 1, "uptimePct": 94, "batchSize": 250, "changeoverTimeSec": 1200},
                },
                {"id": "i1", "type": "inventory", "position": {"x": 360, "y": 0}, "data": {"label": "I1", "quantity": 1500}},
                {"id": "i2", "type": "inventory", "position": {"x": 360, "y": 200}, "data": {"label": "I2", "quantity": 750}},
                {
                    "id": "p3",
                    "type": "assembly_process",
                    "position": {"x": 480, "y": 100},
                    "data": {"label": "P3 配研", "cycleTimeSec": 85, "bomMultiplier": 1, "uptimePct": 88, "batchSize": 100, "changeoverTimeSec": 900},
                },
                {"id": "cust", "type": "customer", "position": {"x": 620, "y": 100}, "data": {"label": "客户"}},
            ],
            "edges": [
                {"id": "e-sa", "source": "sup-a", "target": "i0-a", "data": {"flowKind": "transport", "transitDays": 4.0}},
                {"id": "e-sb", "source": "sup-b", "target": "i0-b", "data": {"flowKind": "transport", "transitDays": 3.0}},
                {"id": "e-a1", "source": "i0-a", "target": "p1", "data": {"flowKind": "push"}},
                {"id": "e-a2", "source": "p1", "target": "i1", "data": {"flowKind": "push"}},
                {"id": "e-a3", "source": "i1", "target": "p3", "data": {"flowKind": "push", "bomMultiplier": 2.0}},
                {"id": "e-b1", "source": "i0-b", "target": "p2", "data": {"flowKind": "push"}},
                {"id": "e-b2", "source": "p2", "target": "i2", "data": {"flowKind": "push"}},
                {"id": "e-b3", "source": "i2", "target": "p3", "data": {"flowKind": "push", "bomMultiplier": 1.0}},
                {"id": "e-p3c", "source": "p3", "target": "cust", "data": {"flowKind": "transport", "transitDays": 0.0}},
            ],
        }
    )
    kpi = calculate_vsm_kpis(g, customer_demand_per_day=500.0, available_time_sec_per_day=54000.0)
    pm_map = {m.node_id: m for m in kpi.process_metrics}
    assert pm_map["p1"].bom_multiplier == pytest.approx(2.0)
    assert pm_map["p1"].node_takt_time_sec == pytest.approx(54.0)
    assert pm_map["p2"].bom_multiplier == pytest.approx(1.0)
    assert pm_map["p2"].node_takt_time_sec == pytest.approx(108.0)
    assert pm_map["p3"].bom_multiplier == pytest.approx(1.0)
    assert pm_map["p3"].node_takt_time_sec == pytest.approx(108.0)
    assert kpi.line_balance_efficiency_pct <= 100.0

    seg_days: dict[str, float] = {}
    for st in kpi.stream_timelines:
        for seg in st.segments:
            seg_days[seg.id] = seg.duration_days
    assert seg_days["i0-a"] == pytest.approx(3.0)
    assert seg_days["i1"] == pytest.approx(1.5)
    assert seg_days["i0-b"] == pytest.approx(3.0)
    assert seg_days["i2"] == pytest.approx(1.5)
