"""多产品组并行分流、并行溢出策略（exitStrategy）与共享机台外部订单占用回归测试。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph
from backend.seed import build_multiproduct_branch_graph
from backend.sim_engine import run_discrete_simulation


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_mp_branch.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def _mp_products() -> list[ProductOut]:
    return [
        ProductOut(id="p-a", project_id="mp", name="Raw_A", sku_code="RAW-A", daily_demand=400.0, mix_ratio=0.4),
        ProductOut(id="p-b", project_id="mp", name="Raw_B", sku_code="RAW-B", daily_demand=300.0, mix_ratio=0.3),
        ProductOut(id="p-c", project_id="mp", name="Raw_C", sku_code="RAW-C", daily_demand=300.0, mix_ratio=0.3),
    ]


def test_multiproduct_branch_static_takt_timelines_and_foreign_occupancy():
    graph = VsmGraph.model_validate(build_multiproduct_branch_graph())
    prods = _mp_products()

    kpi = calculate_vsm_kpis(
        graph=graph,
        customer_demand_per_day=1000.0,
        available_time_sec_per_day=28800.0,
        products=prods,
    )

    pm_map = {m.node_id: m for m in kpi.process_metrics}
    # 1. 节点专属节拍：Receiving 承接 A+B+C=1000 -> 28.8s；Drilling 仅 A=400 -> 72.0s；Prep1 B+C=600 -> 48.0s
    assert pm_map["mp-recv"].routed_daily_demand == pytest.approx(1000.0)
    assert pm_map["mp-recv"].node_takt_time_sec == pytest.approx(28.8)
    assert pm_map["mp-recv"].accepted_products == ["Raw_A", "Raw_B", "Raw_C"]

    assert pm_map["mp-drill"].routed_daily_demand == pytest.approx(400.0)
    assert pm_map["mp-drill"].node_takt_time_sec == pytest.approx(72.0)
    assert pm_map["mp-drill"].accepted_products == ["Raw_A"]

    assert pm_map["mp-prep1"].routed_daily_demand == pytest.approx(600.0)
    assert pm_map["mp-prep1"].node_takt_time_sec == pytest.approx(48.0)
    assert pm_map["mp-prep1"].accepted_products == ["Raw_B", "Raw_C"]

    # 2. 共享机台外部订单占用（time_share 25%）：本线 36/48=75% + 外部 25% = 100%，剩余有效工时 75% -> 理论日产能 600 件
    prep2 = pm_map["mp-prep2"]
    assert prep2.foreign_load_pct == pytest.approx(25.0)
    assert prep2.foreign_occupied_min_per_day == pytest.approx(120.0)
    assert prep2.load_ratio_pct == pytest.approx(100.0)
    assert prep2.daily_capacity == pytest.approx(600.0)

    # 3. 验证 demand_ct 模式外部占用（不污染本线总前置期 PLT）
    base_plt = kpi.total_lead_time_days
    raw_demand_graph = build_multiproduct_branch_graph()
    for n in raw_demand_graph["nodes"]:
        if n["id"] == "mp-drill":
            n["data"]["foreignOrders"] = [
                {"name": "外协代工", "mode": "demand_ct", "dailyDemand": 100, "cycleTimeSec": 36}
            ]
    kpi_dem = calculate_vsm_kpis(VsmGraph.model_validate(raw_demand_graph), 1000.0, 28800.0, products=prods)
    drill_dem = next(m for m in kpi_dem.process_metrics if m.node_id == "mp-drill")
    # 100 * 36 = 3600s / 28800s = 12.5%；本线负荷 60/72=83.33% + 12.5% = 95.83%；PLT 不被外来订单拉长
    assert drill_dem.foreign_load_pct == pytest.approx(12.5)
    assert drill_dem.load_ratio_pct == pytest.approx(83.33 + 12.5, abs=0.1)
    assert kpi_dem.total_lead_time_days == pytest.approx(base_plt)

    # 4. 分产品时间梯仅保留各自允许路径（Raw_A 不含 Preparation，Raw_B/C 不含 Drilling）
    assert len(kpi.product_timelines) == 3
    tl_a = next(t for t in kpi.product_timelines if t.product_name == "Raw_A")
    tl_b = next(t for t in kpi.product_timelines if t.product_name == "Raw_B")
    ids_a = {s.id for s in tl_a.segments}
    ids_b = {s.id for s in tl_b.segments}
    assert "mp-drill" in ids_a and "mp-coat" in ids_a
    assert "mp-prep1" not in ids_a and "mp-prep2" not in ids_a
    assert "mp-prep1" in ids_b and "mp-prep2" in ids_b
    assert "mp-drill" not in ids_b and "mp-coat" not in ids_b


def test_parallel_overflow_static_split_strategies():
    # 上游 FIFO 容量/日需 600 件，下游两台并行工序（各自 480 件/天产能）
    def _make_split_graph(strategy: str) -> VsmGraph:
        return VsmGraph.model_validate(
            {
                "nodes": [
                    {"id": "s1", "type": "supplier", "position": {"x": 0, "y": 100}, "data": {"label": "供应商"}},
                    {
                        "id": "fifo",
                        "type": "fifo_lane",
                        "position": {"x": 160, "y": 200},
                        "data": {"label": "分派通道", "quantity": 0, "maxCapacity": 50, "exitStrategy": strategy},
                    },
                    {
                        "id": "m1",
                        "type": "process",
                        "position": {"x": 360, "y": 100},
                        "data": {"label": "主机位1", "cycleTimeSec": 60, "machines": 1, "uptimePct": 100, "yieldPct": 100},
                    },
                    {
                        "id": "m2",
                        "type": "process",
                        "position": {"x": 360, "y": 300},
                        "data": {"label": "溢出机位2", "cycleTimeSec": 60, "machines": 1, "uptimePct": 100, "yieldPct": 100},
                    },
                    {"id": "c1", "type": "customer", "position": {"x": 560, "y": 200}, "data": {"label": "客户"}},
                ],
                "edges": [
                    {"id": "e1", "source": "s1", "target": "fifo", "data": {"flowKind": "push"}},
                    {"id": "e2", "source": "fifo", "target": "m1", "data": {"flowKind": "push"}},
                    {"id": "e3", "source": "fifo", "target": "m2", "data": {"flowKind": "push"}},
                    {"id": "e4", "source": "m1", "target": "c1", "data": {"flowKind": "push"}},
                    {"id": "e5", "source": "m2", "target": "c1", "data": {"flowKind": "push"}},
                ],
            }
        )

    prods = [
        ProductOut(id="pa", project_id="p", name="P1", sku_code="P1", daily_demand=300, mix_ratio=0.5),
        ProductOut(id="pb", project_id="p", name="P2", sku_code="P2", daily_demand=300, mix_ratio=0.5),
    ]
    # start_with_1：主机位1满载吃满 480 件/天，剩余 120 件溢出给机位2
    k_sw1 = calculate_vsm_kpis(_make_split_graph("start_with_1"), 600.0, 28800.0, products=prods)
    pm_sw1 = {m.node_id: m for m in k_sw1.process_metrics}
    assert pm_sw1["m1"].routed_daily_demand == pytest.approx(480.0)
    assert pm_sw1["m2"].routed_daily_demand == pytest.approx(120.0)
    assert pm_sw1["m1"].load_ratio_pct == pytest.approx(100.0)
    assert pm_sw1["m2"].load_ratio_pct == pytest.approx(25.0)

    # first_free：按产能权重 1:1 均分（各 300 件/天）
    k_ff = calculate_vsm_kpis(_make_split_graph("first_free"), 600.0, 28800.0, products=prods)
    pm_ff = {m.node_id: m for m in k_ff.process_metrics}
    assert pm_ff["m1"].routed_daily_demand == pytest.approx(300.0)
    assert pm_ff["m2"].routed_daily_demand == pytest.approx(300.0)


def test_multiproduct_branch_simulation_overflow_foreign_and_api(client: TestClient):
    # 1. 模板项目创建接口 + KPI + DES 仿真端到端检查
    tpl = client.post("/api/projects/template/multiproduct-branch")
    assert tpl.status_code == 201
    proj = tpl.json()
    assert len(proj["products"]) == 3
    alt_id = proj["alternatives"][0]["id"]

    kpi_r = client.get(f"/api/alternatives/{alt_id}/kpis")
    assert kpi_r.status_code == 200
    assert len(kpi_r.json()["product_timelines"]) == 3

    # 2. 离散仿真验证分流路由、Tunnel_II 溢出、Preparation_2 外单抢占及分产品统计
    graph = VsmGraph.model_validate(build_multiproduct_branch_graph())
    prods = _mp_products()
    sim = run_discrete_simulation(
        graph=graph,
        customer_demand_per_day=1000.0,
        available_time_sec_per_day=28800.0,
        config=SimulationConfigIn(
            sim_days=8.0,
            warmup_days=2.0,
            replications=2,
            base_seed=42,
            ct_cv=0.0,
            enable_breakdowns=False,
        ),
        products=prods,
    )

    pm_sim = {m.node_id: m for m in sim.process_metrics}
    # Receiving 约加工全量 ~1000/天 * 6天，Drilling 仅加工 Raw_A (~400/天)，Prep1 加工 Raw_B+C (~600/天)
    assert pm_sim["mp-drill"].completed_units > 1500
    assert pm_sim["mp-prep1"].completed_units > pm_sim["mp-drill"].completed_units
    # Tunnel_I 与 Tunnel_II 在溢出策略下均有加工完工，且主通道 Tunnel_I 承担负荷 >= 溢出通道 Tunnel_II
    assert pm_sim["mp-tunnel1"].completed_units >= pm_sim["mp-tunnel2"].completed_units > 0
    # Preparation_2 实测外部工单加工占比约 25%，且外来完工不计入本线成品交付量
    prep2 = pm_sim["mp-prep2"]
    assert 15.0 <= prep2.foreign_working_pct <= 35.0
    assert prep2.foreign_completed_units > 100
    assert sim.avg_daily_throughput <= 1050.0

    # 分产品仿真 KPI 明细覆盖全部 3 个产品族
    assert len(sim.product_metrics) == 3
    by_name = {p.product_name: p for p in sim.product_metrics}
    assert set(by_name.keys()) == {"Raw_A", "Raw_B", "Raw_C"}
    assert by_name["Raw_A"].total_completed_units > 1500
    assert by_name["Raw_B"].total_completed_units > 1000
    assert by_name["Raw_C"].total_completed_units > 1000
    for p_stat in sim.product_metrics:
        assert p_stat.avg_lead_time_days > 0
        # 欠交模型下按期满足率会被旧欠交挤占，各产品族「都能交付」用最终交付率衡量
        assert p_stat.final_delivery_rate_pct >= 80.0
