"""中优先（分析可视化与参数透明化）功能回归测试：
1. 多产品独立时间梯（product_timelines）
2. 跨工序共享工人池静态超载告警与人数去重
3. 共享工人池 DES 操作员争用约束
4. 韧性应对策略一键对比接口（安全库存 / 双源备援 / 加班恢复）
"""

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
    db_file = tmp_path / "test_medium_priority.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_multi_product_independent_timelines():
    prods = [
        ProductOut(id="p1", project_id="pr", name="SKU-A", sku_code="A", daily_demand=300, mix_ratio=0.75),
        ProductOut(id="p2", project_id="pr", name="SKU-B", sku_code="B", daily_demand=100, mix_ratio=0.25),
    ]
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "sup1", "type": "supplier", "position": {"x": 0, "y": 100}, "data": {"label": "供应商"}},
                {
                    "id": "inv1",
                    "type": "inventory",
                    "position": {"x": 180, "y": 200},
                    "data": {
                        "label": "原料库",
                        "quantity": 400,
                        "productEntries": [
                            {"productName": "SKU-A", "quantity": 300},
                            {"productName": "SKU-B", "quantity": 200},
                        ],
                    },
                },
                {
                    "id": "proc1",
                    "type": "process",
                    "position": {"x": 380, "y": 200},
                    "data": {
                        "label": "精密加工",
                        "cycleTimeSec": 45,
                        "machines": 1,
                        "productEntries": [
                            {"productName": "SKU-A", "cycleTimeSec": 30},
                            {"productName": "SKU-B", "cycleTimeSec": 90},
                        ],
                    },
                },
                {"id": "cust1", "type": "customer", "position": {"x": 600, "y": 100}, "data": {"label": "客户"}},
            ],
            "edges": [
                {"id": "e1", "source": "sup1", "target": "inv1", "data": {"flowKind": "push"}},
                {"id": "e2", "source": "inv1", "target": "proc1", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "proc1", "target": "cust1", "data": {"flowKind": "push"}},
            ],
        }
    )

    kpi = calculate_vsm_kpis(g, 400.0, 28800.0, products=prods)
    assert len(kpi.product_timelines) == 2

    tl_a = next(t for t in kpi.product_timelines if t.product_name == "SKU-A")
    tl_b = next(t for t in kpi.product_timelines if t.product_name == "SKU-B")

    # SKU-A: 原料库存 300 / 300 = 1.0 天 NVA；加工 CT = 30s VA
    assert tl_a.daily_demand == pytest.approx(300.0)
    assert tl_a.total_va_sec == pytest.approx(30.0)
    assert tl_a.total_nva_sec == pytest.approx(28800.0)
    assert tl_a.total_lead_time_days == pytest.approx(1.0 + 30.0 / 28800.0, rel=1e-3)

    # SKU-B: 原料库存 200 / 100 = 2.0 天 NVA；加工 CT = 90s VA
    assert tl_b.daily_demand == pytest.approx(100.0)
    assert tl_b.total_va_sec == pytest.approx(90.0)
    assert tl_b.total_nva_sec == pytest.approx(57600.0)
    assert tl_b.total_lead_time_days == pytest.approx(2.0 + 90.0 / 28800.0, rel=1e-3)


def _make_worker_pool_graph(total_workers: int, portion_pct: float) -> VsmGraph:
    return VsmGraph.model_validate(
        {
            "nodes": [
                {
                    "id": "wp1",
                    "type": "worker_pool",
                    "position": {"x": 300, "y": 420},
                    "data": {"label": "线边共享班组", "totalWorkers": total_workers},
                },
                {
                    "id": "inv1",
                    "type": "inventory",
                    "position": {"x": 50, "y": 200},
                    "data": {"label": "在制入口", "quantity": 500},
                },
                {
                    "id": "p1",
                    "type": "process",
                    "position": {"x": 220, "y": 200},
                    "data": {
                        "label": "前段机加",
                        "cycleTimeSec": 60,
                        "changeoverTimeSec": 0,
                        "machines": 1,
                        "operators": 1,
                        "uptimePct": 100,
                        "yieldPct": 100,
                        "sharedWorkerGroup": "wp1",
                        "workingTimePortionPct": portion_pct,
                    },
                },
                {
                    "id": "inv2",
                    "type": "inventory",
                    "position": {"x": 400, "y": 200},
                    "data": {"label": "中间缓冲", "quantity": 300},
                },
                {
                    "id": "p2",
                    "type": "process",
                    "position": {"x": 580, "y": 200},
                    "data": {
                        "label": "后段装配",
                        "cycleTimeSec": 60,
                        "changeoverTimeSec": 0,
                        "machines": 1,
                        "operators": 1,
                        "uptimePct": 100,
                        "yieldPct": 100,
                        "sharedWorkerGroup": "wp1",
                        "workingTimePortionPct": portion_pct,
                    },
                },
                {
                    "id": "cust1",
                    "type": "customer",
                    "position": {"x": 780, "y": 100},
                    "data": {"label": "客户"},
                },
            ],
            "edges": [
                {"id": "e1", "source": "inv1", "target": "p1", "data": {"flowKind": "push"}},
                {"id": "e2", "source": "p1", "target": "inv2", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "inv2", "target": "p2", "data": {"flowKind": "push"}},
                {"id": "e4", "source": "p2", "target": "cust1", "data": {"flowKind": "push"}},
            ],
        }
    )


def test_worker_pool_overload_and_des_contention():
    g_tight = _make_worker_pool_graph(total_workers=1, portion_pct=60.0)
    kpi = calculate_vsm_kpis(g_tight, 400.0, 28800.0)

    assert kpi.total_operators == 1
    assert len(kpi.worker_pool_metrics) == 1
    wpm = kpi.worker_pool_metrics[0]
    assert wpm.headcount == 1
    assert wpm.allocated_pct == pytest.approx(120.0)
    assert wpm.required_headcount == pytest.approx(1.2)
    assert wpm.overloaded is True
    assert set(wpm.assigned_processes) == {"前段机加", "后段装配"}
    assert any(w.code == "worker_overload" and w.node_id == "wp1" for w in kpi.warnings)

    g_two = _make_worker_pool_graph(total_workers=2, portion_pct=60.0)
    cfg = SimulationConfigIn(
        sim_days=5,
        warmup_days=0,
        replications=1,
        base_seed=42,
        ct_cv=0.0,
        enable_breakdowns=False,
    )
    sim_one = run_discrete_simulation(g_tight, 400.0, 28800.0, cfg)
    sim_two = run_discrete_simulation(g_two, 400.0, 28800.0, cfg)

    # 1 名工人被两道 60s 工序串行争用，总产出约减半（<= 250 件/天 vs >= 350 件/天）
    assert sim_one.avg_daily_throughput < sim_two.avg_daily_throughput * 0.75
    assert sim_two.avg_daily_throughput >= 350.0


def test_api_resilience_compare_strategies(client: TestClient):
    tpl = client.post("/api/projects/template/simvsm-example")
    assert tpl.status_code == 201
    proj = tpl.json()
    alt_id = proj["alternatives"][0]["id"]

    # 找到第一道工序节点作为设备停机目标
    alt_detail = client.get(f"/api/alternatives/{alt_id}").json()
    proc_node = next(n for n in alt_detail["graph"]["nodes"] if n["type"] == "process")

    resp = client.post(
        f"/api/alternatives/{alt_id}/resilience/compare-strategies",
        json={
            "disruption": {
                "disruption_type": "machine_breakdown",
                "target_node_id": proc_node["id"],
                "start_day": 4.0,
                "duration_days": 3.0,
                "severity": 1.0,
            },
            "sim_days": 12.0,
            "warmup_days": 2.0,
            "replications": 2,
            "base_seed": 42,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["alternative_id"] == alt_id
    items = body["items"]
    assert len(items) == 4

    kinds = [it["strategy_kind"] for it in items]
    assert kinds == ["none", "extra_safety_stock", "dual_sourcing", "overtime_recovery"]

    none_item = next(it for it in items if it["strategy_kind"] == "none")
    assert none_item["saved_units_vs_none"] == 0.0
    assert none_item["score_gain_vs_none"] == 0.0

    for it in items:
        assert 0.0 <= it["result"]["resilience_score"] <= 100.0
        assert len(it["result"]["recovery_series"]) >= 10
