"""P0-4 回归：混线（多品种专用支路）下的静态系统产能口径。

修复前的问题：
- `_compute_split_network_capacity()` 只看节点产能与物料边，不看品种路径与需求比例，
  专用支路的闲置产能会被计入系统产能（多产品分支模板 900/50/50：静态 1080，DES 实测约 580）；
- `lead_process` 节点不进静态 `process_metrics`，在最大流网络中被当成无限容量。

修复后的口径：
- 无品种路径约束时保持原网络最大流（`capacity_basis = network_max_flow`）；
- 存在专用支路（某节点显式只承接部分品种）时改用按品种路径 + 共享节点容量 + 需求上限的
  最大可交付量（`capacity_basis = mix_constrained`），并给出分品种可达量与缺口；
- `unconstrained_daily_capacity` 保留不限品种的设备理论总产能，仅供设备潜力参考；
- BOM/合流或退化拓扑仍回退各工序最小值（`min_fallback`）；
- `lead_process` 按 leadTime×并发折算后纳入静态网络（与 DES 口径一致）。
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


def test_mix_constrained_capacity_matches_des_on_branch_template():
    """900/50/50：静态约束口径 580（对照 DES 约 581），不限品种 1080。"""
    graph = VsmGraph.model_validate(build_multiproduct_branch_graph())
    products = _mp_products(900.0, 50.0, 50.0)
    kpi = calculate_vsm_kpis(graph, 1000.0, AVAIL, products=products)

    assert kpi.capacity_basis == "mix_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(580.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(1080.0, rel=1e-3)
    assert kpi.takt_attainment_pct == pytest.approx(58.0, abs=0.5)

    by_name = {p.product_name: p for p in kpi.product_capacity}
    assert set(by_name) == {"Raw_A", "Raw_B", "Raw_C"}
    assert by_name["Raw_A"].daily_demand == pytest.approx(900.0)
    assert by_name["Raw_A"].attainable == pytest.approx(480.0)
    assert by_name["Raw_A"].gap == pytest.approx(420.0)
    assert by_name["Raw_A"].restricted is True
    assert by_name["Raw_B"].attainable == pytest.approx(50.0)
    assert by_name["Raw_C"].attainable == pytest.approx(50.0)
    assert by_name["Raw_B"].gap == pytest.approx(0.0)

    codes = _warning_codes(kpi)
    assert "mix_constrained_capacity" in codes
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
    assert res.static_capacity_basis == "mix_constrained"
    assert res.static_daily_capacity == pytest.approx(580.0, rel=1e-3)
    assert res.static_unconstrained_daily_capacity == pytest.approx(1080.0, rel=1e-3)
    # 约束口径与 DES 实测的差距应在 5% 以内（修复前静态 1080 相对 DES 高估约 86%）
    assert abs(res.avg_daily_throughput - kpi.theoretical_daily_capacity) / kpi.theoretical_daily_capacity <= 0.05


def test_mix_constrained_without_shortfall_when_capacity_sufficient():
    """模板默认 400/300/300：各品种需求均可满足，无缺口告警。"""
    graph = VsmGraph.model_validate(build_multiproduct_branch_graph())
    kpi = calculate_vsm_kpis(graph, 1000.0, AVAIL, products=_mp_products(400.0, 300.0, 300.0))

    assert kpi.capacity_basis == "mix_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(1000.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(1080.0, rel=1e-3)
    assert all(p.gap == pytest.approx(0.0) for p in kpi.product_capacity)
    assert "mix_capacity_shortfall" not in _warning_codes(kpi)
    assert "mix_constrained_capacity" in _warning_codes(kpi)


def test_single_product_keeps_network_max_flow():
    """单品种串行线：口径与数值保持不变（黄金案例 A 口径）。"""
    graph = VsmGraph.model_validate(
        {
            "nodes": [_sup(), _proc("p1", 60.0), _cust(demand=240.0)],
            "edges": [_edge("e1", "sup", "p1"), _edge("e2", "p1", "cust")],
        }
    )
    kpi = calculate_vsm_kpis(graph, 240.0, AVAIL)
    assert kpi.capacity_basis == "network_max_flow"
    assert kpi.theoretical_daily_capacity == pytest.approx(480.0)
    assert kpi.unconstrained_daily_capacity == pytest.approx(480.0)
    assert kpi.product_capacity == []
    assert "mix_constrained_capacity" not in _warning_codes(kpi)


def test_multi_product_without_path_restrictions_keeps_network_max_flow():
    """多品种但无专用支路（节点未声明品种子集）：仍取设备网络最大流。"""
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
    assert kpi.capacity_basis == "network_max_flow"
    assert kpi.theoretical_daily_capacity == pytest.approx(480.0)
    assert kpi.unconstrained_daily_capacity == pytest.approx(480.0)
    assert kpi.product_capacity == []


def test_bom_merge_keeps_min_fallback():
    """含装配合流：仍回退各工序最小值，不做混线约束。"""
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
    assert kpi.capacity_basis == "min_fallback"
    expected = min(m.daily_capacity for m in kpi.process_metrics)
    assert kpi.theoretical_daily_capacity == pytest.approx(expected, rel=1e-6)
    assert kpi.unconstrained_daily_capacity == pytest.approx(expected, rel=1e-6)
    assert kpi.product_capacity == []


def test_shared_bottleneck_contention_never_overestimates():
    """两品种共用瓶颈：约束口径总量受共享产能限制，且不超过不限品种口径。"""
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

    assert kpi.capacity_basis == "mix_constrained"
    assert kpi.unconstrained_daily_capacity == pytest.approx(300.0, rel=1e-3)
    assert kpi.theoretical_daily_capacity == pytest.approx(300.0, rel=1e-3)
    assert kpi.theoretical_daily_capacity <= kpi.unconstrained_daily_capacity + 1e-6
    total = sum(p.attainable for p in kpi.product_capacity)
    assert total == pytest.approx(300.0, rel=1e-3)
    assert all(p.attainable <= p.daily_demand + 1e-6 for p in kpi.product_capacity)


def test_lead_process_capacity_constrains_static_network():
    """lead_process 瓶颈纳入静态网络（修复前被当成无限容量）。"""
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
    assert kpi.capacity_basis == "network_max_flow"
    # 28800s / 600s × 1 = 48 件/天；工序 p1 产能 1000 件/天不构成约束
    assert kpi.theoretical_daily_capacity == pytest.approx(48.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(48.0, rel=1e-3)


def test_mix_capacity_is_deterministic():
    graph = VsmGraph.model_validate(build_multiproduct_branch_graph())
    products = _mp_products(900.0, 50.0, 50.0)
    first = calculate_vsm_kpis(graph, 1000.0, AVAIL, products=products)
    second = calculate_vsm_kpis(graph, 1000.0, AVAIL, products=products)
    assert first.theoretical_daily_capacity == second.theoretical_daily_capacity
    assert [(p.product_name, p.attainable) for p in first.product_capacity] == [
        (p.product_name, p.attainable) for p in second.product_capacity
    ]
