"""多品种 / 专用支路 / 合流 / lead_process 场景下的静态主指标回归。

P0-5 起主指标统一为「按当前需求结构的可交付量」（`capacity_basis = demand_constrained`）：
- 计入品种路径（显式承接声明）、合流 BOM 配比与共享节点争用，封顶于各品种日需求；
- 产能不足时按瓶颈分组同比例削减（注水 / 最大最小公平）；
- `unconstrained_daily_capacity` 为不限品种的设备理论总产能，仅作诊断参考；
- 旧口径 `network_max_flow` / `mix_constrained` / `min_fallback` 仅保留在历史结果中。

对照基准：DES 的客户实发量（`customer_daily_shipments`），而非不受需求封顶的工序产出。
"""

from __future__ import annotations

import pytest

from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph
from backend.seed import build_multiproduct_branch_graph
from backend.sim_engine import run_discrete_simulation

AVAIL = 28800.0


def _sup(nid: str = "sup") -> dict:
    return {
        "id": nid,
        "type": "supplier",
        "position": {"x": 0, "y": 0},
        "data": {"label": "供应商", "deliveryFrequencyDays": 1, "batchSize": 100000, "reliabilityPct": 100},
    }


def _cust(nid: str = "cust", demand: float = 0) -> dict:
    return {
        "id": nid,
        "type": "customer",
        "position": {"x": 900, "y": 0},
        "data": {"label": "客户", "dailyDemand": demand},
    }


def _proc(nid: str, ct: float, entries: list[dict] | None = None) -> dict:
    data = {
        "label": nid,
        "cycleTimeSec": ct,
        "changeoverTimeSec": 0,
        "batchSize": 1,
        "machines": 1,
        "operators": 0,
        "uptimePct": 100,
        "yieldPct": 100,
        "isValueAdding": True,
        "exitStrategy": "first_free",
    }
    if entries:
        data["productEntries"] = entries
    return {"id": nid, "type": "process", "position": {"x": 300, "y": 0}, "data": data}


def _edge(eid: str, s: str, t: str) -> dict:
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": {"flowKind": "push"}}


def _mp_products(a: float, b: float, c: float) -> list[ProductOut]:
    total = a + b + c
    return [
        ProductOut(id="p-a", project_id="mp", name="Raw_A", sku_code="RAW-A", daily_demand=a, mix_ratio=a / total),
        ProductOut(id="p-b", project_id="mp", name="Raw_B", sku_code="RAW-B", daily_demand=b, mix_ratio=b / total),
        ProductOut(id="p-c", project_id="mp", name="Raw_C", sku_code="RAW-C", daily_demand=c, mix_ratio=c / total),
    ]


def _warning_codes(kpi) -> set[str]:
    return {w.code for w in kpi.warnings}


def test_branch_template_deliverable_matches_des():
    """900/50/50：可交付量 580（对照 DES 实发量），设备理论总产能 1080 仅作诊断。"""
    graph = VsmGraph.model_validate(build_multiproduct_branch_graph())
    products = _mp_products(900.0, 50.0, 50.0)
    kpi = calculate_vsm_kpis(graph, 1000.0, AVAIL, products=products)

    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(580.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(1080.0, rel=1e-3)
    assert kpi.takt_attainment_pct == pytest.approx(58.0, abs=0.5)

    by_name = {p.product_name: p for p in kpi.product_capacity}
    assert set(by_name) == {"Raw_A", "Raw_B", "Raw_C"}
    assert by_name["Raw_A"].daily_demand == pytest.approx(900.0)
    assert by_name["Raw_A"].attainable == pytest.approx(480.0)
    assert by_name["Raw_A"].gap == pytest.approx(420.0)
    assert by_name["Raw_A"].fill_rate_pct == pytest.approx(53.33, abs=0.1)
    assert by_name["Raw_A"].restricted is True
    assert by_name["Raw_A"].binding_labels
    assert by_name["Raw_B"].attainable == pytest.approx(50.0)
    assert by_name["Raw_C"].attainable == pytest.approx(50.0)
    assert by_name["Raw_B"].gap == pytest.approx(0.0)

    codes = _warning_codes(kpi)
    assert "demand_constrained_capacity" in codes
    assert "mix_capacity_shortfall" in codes

    res = run_discrete_simulation(
        graph,
        1000.0,
        AVAIL,
        SimulationConfigIn(
            sim_days=20.0,
            warmup_days=3.0,
            replications=1,
            base_seed=42,
            ct_cv=0.0,
            enable_breakdowns=False,
            enable_rework=False,
        ),
        products=products,
    )
    assert res.static_capacity_basis == "demand_constrained"
    assert res.static_daily_capacity == pytest.approx(580.0, rel=1e-3)
    assert res.static_unconstrained_daily_capacity == pytest.approx(1080.0, rel=1e-3)
    # 可交付量与 DES 客户实发量的差距应在 5% 以内（修复前静态 1080 相对 DES 高估约 86%）
    assert abs(res.customer_daily_shipments - kpi.theoretical_daily_capacity) / kpi.theoretical_daily_capacity <= 0.05


def test_branch_template_without_shortfall_when_capacity_sufficient():
    """模板默认 400/300/300：各品种需求均可满足，无缺口告警。"""
    graph = VsmGraph.model_validate(build_multiproduct_branch_graph())
    kpi = calculate_vsm_kpis(graph, 1000.0, AVAIL, products=_mp_products(400.0, 300.0, 300.0))

    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(1000.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(1080.0, rel=1e-3)
    assert all(p.gap == pytest.approx(0.0) for p in kpi.product_capacity)
    assert "mix_capacity_shortfall" not in _warning_codes(kpi)
    assert "demand_constrained_capacity" in _warning_codes(kpi)


def test_single_product_capped_by_demand():
    """单品种串行线：可交付量封顶于需求 240，设备理论总产能 480 仅作诊断。"""
    graph = VsmGraph.model_validate(
        {
            "nodes": [_sup(), _proc("p1", 60.0), _cust(demand=240.0)],
            "edges": [_edge("e1", "sup", "p1"), _edge("e2", "p1", "cust")],
        }
    )
    kpi = calculate_vsm_kpis(graph, 240.0, AVAIL)
    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(240.0)
    assert kpi.unconstrained_daily_capacity == pytest.approx(480.0)
    assert len(kpi.product_capacity) == 1
    assert kpi.product_capacity[0].attainable == pytest.approx(240.0)
    assert "mix_capacity_shortfall" not in _warning_codes(kpi)


def test_multi_product_without_path_restrictions_capped_by_demand():
    """多品种但无专用支路（节点未声明品种子集）：可交付量等于需求合计 400。"""
    graph = VsmGraph.model_validate(
        {
            "nodes": [_sup(), _proc("p1", 60.0), _cust(demand=400.0)],
            "edges": [_edge("e1", "sup", "p1"), _edge("e2", "p1", "cust")],
        }
    )
    products = [
        ProductOut(id="p-a", project_id="x", name="A", sku_code="A", daily_demand=200.0, mix_ratio=0.5),
        ProductOut(id="p-b", project_id="x", name="B", sku_code="B", daily_demand=200.0, mix_ratio=0.5),
    ]
    kpi = calculate_vsm_kpis(graph, 400.0, AVAIL, products=products)
    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(400.0)
    assert kpi.unconstrained_daily_capacity == pytest.approx(480.0)
    assert {p.product_name: p.attainable for p in kpi.product_capacity} == {"A": 200.0, "B": 200.0}


def test_bom_merge_deliverable_capped_by_demand():
    """含装配合流（默认 2:1）：可交付量封顶于需求 200，诊断值取各工序 BOM 折算产能最小值。"""
    graph = VsmGraph.model_validate(
        {
            "nodes": [
                _sup(),
                _proc("p1", 60.0),
                _proc("p2", 60.0),
                {
                    "id": "asm",
                    "type": "assembly_process",
                    "position": {"x": 600, "y": 0},
                    "data": {
                        "label": "装配",
                        "cycleTimeSec": 100,
                        "changeoverTimeSec": 0,
                        "batchSize": 1,
                        "machines": 1,
                        "operators": 0,
                        "uptimePct": 100,
                        "yieldPct": 100,
                        "isValueAdding": True,
                    },
                },
                _cust(demand=200.0),
            ],
            "edges": [
                _edge("e1", "sup", "p1"),
                _edge("e2", "sup", "p2"),
                _edge("e3", "p1", "asm"),
                _edge("e4", "p2", "asm"),
                _edge("e5", "asm", "cust"),
            ],
        }
    )
    kpi = calculate_vsm_kpis(graph, 200.0, AVAIL)
    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(200.0, rel=1e-3)
    expected = min(m.daily_capacity for m in kpi.process_metrics)
    assert kpi.unconstrained_daily_capacity == pytest.approx(expected, rel=1e-6)
    assert len(kpi.product_capacity) == 1
    assert kpi.product_capacity[0].attainable == pytest.approx(200.0)


def test_shared_bottleneck_contention_never_overestimates():
    """两品种共用瓶颈：可交付量受共享产能限制，且不超过设备理论总产能。"""
    graph = VsmGraph.model_validate(
        {
            "nodes": [
                _sup(),
                _proc("pa", 40.0, [{"productName": "A", "cycleTimeSec": 40, "yieldPct": 100}]),
                _proc("pb", 40.0, [{"productName": "B", "cycleTimeSec": 40, "yieldPct": 100}]),
                _proc(
                    "shared",
                    96.0,
                    [
                        {"productName": "A", "cycleTimeSec": 96, "yieldPct": 100},
                        {"productName": "B", "cycleTimeSec": 96, "yieldPct": 100},
                    ],
                ),
                _cust(demand=400.0),
            ],
            "edges": [
                _edge("e1", "sup", "pa"),
                _edge("e2", "sup", "pb"),
                _edge("e3", "pa", "shared"),
                _edge("e4", "pb", "shared"),
                _edge("e5", "shared", "cust"),
            ],
        }
    )
    products = [
        ProductOut(id="p-a", project_id="x", name="A", sku_code="A", daily_demand=200.0, mix_ratio=0.5),
        ProductOut(id="p-b", project_id="x", name="B", sku_code="B", daily_demand=200.0, mix_ratio=0.5),
    ]
    kpi = calculate_vsm_kpis(graph, 400.0, AVAIL, products=products)

    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.unconstrained_daily_capacity == pytest.approx(300.0, rel=1e-3)
    assert kpi.theoretical_daily_capacity == pytest.approx(300.0, rel=1e-3)
    assert kpi.theoretical_daily_capacity <= kpi.unconstrained_daily_capacity + 1e-6
    total = sum(p.attainable for p in kpi.product_capacity)
    assert total == pytest.approx(300.0, rel=1e-3)
    assert all(p.attainable <= p.daily_demand + 1e-6 for p in kpi.product_capacity)
    assert all(p.fill_rate_pct == pytest.approx(75.0, abs=0.1) for p in kpi.product_capacity)


def test_lead_process_capacity_constrains_deliverable():
    """lead_process 瓶颈纳入可交付量计算（28800s / 600s × 1 = 48 件/天）。"""
    graph = VsmGraph.model_validate(
        {
            "nodes": [
                _sup(),
                _proc("p1", 28.8),
                {
                    "id": "lp",
                    "type": "lead_process",
                    "position": {"x": 600, "y": 0},
                    "data": {"label": "隧道炉", "leadTimeMin": 10, "maxConcurrency": 1, "isValueAdding": True},
                },
                _cust(demand=100.0),
            ],
            "edges": [_edge("e1", "sup", "p1"), _edge("e2", "p1", "lp"), _edge("e3", "lp", "cust")],
        }
    )
    kpi = calculate_vsm_kpis(graph, 100.0, AVAIL)
    assert kpi.capacity_basis == "demand_constrained"
    # 工序 p1 产能 1000 件/天不构成约束
    assert kpi.theoretical_daily_capacity == pytest.approx(48.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(48.0, rel=1e-3)
    assert kpi.product_capacity[0].fill_rate_pct == pytest.approx(48.0, abs=0.1)
    assert kpi.product_capacity[0].binding_labels == ["隧道炉"]


def test_deliverable_is_deterministic():
    graph = VsmGraph.model_validate(build_multiproduct_branch_graph())
    products = _mp_products(900.0, 50.0, 50.0)
    first = calculate_vsm_kpis(graph, 1000.0, AVAIL, products=products)
    second = calculate_vsm_kpis(graph, 1000.0, AVAIL, products=products)
    assert first.theoretical_daily_capacity == second.theoretical_daily_capacity
    assert [(p.product_name, p.attainable) for p in first.product_capacity] == [
        (p.product_name, p.attainable) for p in second.product_capacity
    ]
