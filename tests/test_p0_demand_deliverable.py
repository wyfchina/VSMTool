"""P0-5 回归：主指标改为「按当前需求结构的可交付量」（注水 / 最大最小公平）。

锁定口径：
- 主指标 `theoretical_daily_capacity` = 按当前需求结构的可交付量（`capacity_basis = demand_constrained`），
  封顶于各品种日需求，计入品种路径、合流 BOM 配比、共享节点争用；
- 产能不足时按瓶颈分组同比例削减（不保主品种、不最大化总量）；
- `unconstrained_daily_capacity` 降级为诊断信息（不限品种的设备理论总产能，保留原口径）；
- 输出分品种可交付量 / 满足率 / 缺口，以及瓶颈约束（节点 × 被卡住的品种）。

对照基准：DES 的客户实发量（`customer_daily_shipments`），而非不受需求封顶的工序产出。
供应商批量取 2000 件/天：既不构成约束，又避免十万级批量在多品种图上的线性扫描开销。
"""

from __future__ import annotations

import pytest

from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph
from backend.sim_engine import run_discrete_simulation

AVAIL = 28800.0
SUPPLIER_BATCH = 2000


def _sup(nid: str, label: str) -> dict:
    return {
        "id": nid,
        "type": "supplier",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "deliveryFrequencyDays": 1, "batchSize": SUPPLIER_BATCH, "reliabilityPct": 100},
    }


def _inv(nid: str, label: str) -> dict:
    return {
        "id": nid,
        "type": "inventory",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "productName": label, "quantity": 0, "delayTimeSec": 0},
    }


def _proc(nid: str, label: str, ct: float, products: list[str], ntype: str = "process") -> dict:
    return {
        "id": nid,
        "type": ntype,
        "position": {"x": 0, "y": 0},
        "data": {
            "label": label,
            "productName": ", ".join(products),
            "isValueAdding": True,
            "cycleTimeSec": ct,
            "changeoverTimeSec": 0,
            "batchSize": 1,
            "transferQuantity": 1,
            "bomMultiplier": 1,
            "machines": 1,
            "operators": 0,
            "uptimePct": 100,
            "yieldPct": 100,
            "availabilityBasis": "processing_time",
            "exitStrategy": "first_free",
            "productEntries": [
                {"productName": p, "cycleTimeSec": ct, "yieldPct": 100} for p in products
            ],
        },
    }


def _cust(nid: str = "c") -> dict:
    return {"id": nid, "type": "customer", "position": {"x": 0, "y": 0}, "data": {"label": "客户", "dailyDemand": 0}}


def _edge(eid: str, s: str, t: str, bom: float | None = None) -> dict:
    data: dict = {"flowKind": "push"}
    if bom is not None:
        data["bomMultiplier"] = bom
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": data}


def _products(a: float, b: float) -> list[ProductOut]:
    total = a + b
    return [
        ProductOut(id="pa", project_id="x", name="A", sku_code="A", daily_demand=a, mix_ratio=a / total),
        ProductOut(id="pb", project_id="x", name="B", sku_code="B", daily_demand=b, mix_ratio=b / total),
    ]


def _static(graph: dict, demand: float, products: list[ProductOut] | None = None):
    return calculate_vsm_kpis(VsmGraph.model_validate(graph), demand, AVAIL, products=products)


def _des(graph: dict, demand: float, products: list[ProductOut] | None = None, sim_days: float = 20.0):
    cfg = SimulationConfigIn(
        sim_days=sim_days,
        warmup_days=3.0,
        replications=1,
        base_seed=42,
        ct_cv=0.0,
        enable_breakdowns=False,
        enable_rework=False,
    )
    return run_discrete_simulation(
        VsmGraph.model_validate(graph), demand, AVAIL, cfg, products=products
    )


def _by_name(kpi) -> dict:
    return {p.product_name: p for p in kpi.product_capacity}


def _constraint(kpi, label: str):
    return next((c for c in kpi.bottleneck_constraints if c.label == label), None)


def graph_h() -> dict:
    """A 专用支路产能 600、需求 100；B 走 2:1 合流（壳体支路折算 300），需求 50。

    旧口径 min_fallback 报 300（节拍达成 100%），实际可交付 150。
    """
    return {
        "nodes": [
            _sup("sa", "供应商A"), _inv("ia", "A原料"), _proc("pa", "PA-专用", 48, ["A"]),
            _sup("sb1", "供应商B1"), _inv("ib1", "B1原料"), _proc("pb1", "PB1-壳体", 48, ["B"]),
            _sup("sb2", "供应商B2"), _inv("ib2", "B2原料"), _proc("pb2", "PB2-阀体", 48, ["B"]),
            _proc("asm", "ASM-装配", 48, ["B"], ntype="assembly_process"),
            _inv("fg", "成品仓"), _cust(),
        ],
        "edges": [
            _edge("e1", "sa", "ia"), _edge("e2", "ia", "pa"), _edge("e3", "pa", "fg"),
            _edge("e4", "sb1", "ib1"), _edge("e5", "ib1", "pb1"), _edge("e6", "pb1", "asm", bom=2.0),
            _edge("e7", "sb2", "ib2"), _edge("e8", "ib2", "pb2"), _edge("e9", "pb2", "asm", bom=1.0),
            _edge("e10", "asm", "fg"), _edge("e11", "fg", "c"),
        ],
    }


def graph_l() -> dict:
    """A 走 1:1 合流（两支路各 480）、需求 900；B 专用支路 480、需求 50。

    旧口径 min_fallback 报 480，实际可交付 530（A 480 + B 50）。
    """
    return {
        "nodes": [
            _sup("sa1", "供应商A1"), _inv("ia1", "A1原料"), _proc("pa1", "PA1", 60, ["A"]),
            _sup("sa2", "供应商A2"), _inv("ia2", "A2原料"), _proc("pa2", "PA2", 60, ["A"]),
            _proc("asma", "ASM-A", 30, ["A"], ntype="assembly_process"),
            _sup("sb", "供应商B"), _inv("ib", "B原料"), _proc("pb", "PB-专用", 60, ["B"]),
            _inv("fg", "成品仓"), _cust(),
        ],
        "edges": [
            _edge("e1", "sa1", "ia1"), _edge("e2", "ia1", "pa1"), _edge("e3", "pa1", "asma", bom=1.0),
            _edge("e4", "sa2", "ia2"), _edge("e5", "ia2", "pa2"), _edge("e6", "pa2", "asma", bom=1.0),
            _edge("e7", "asma", "fg"),
            _edge("e8", "sb", "ib"), _edge("e9", "ib", "pb"), _edge("e10", "pb", "fg"),
            _edge("e11", "fg", "c"),
        ],
    }


def graph_c() -> dict:
    """2:1 合流（壳体 480 件/天、阀体 480、装配 288），需求 200。"""
    return {
        "nodes": [
            _sup("s1", "壳体供应商"), _inv("i_shell", "壳体仓"), _proc("p1", "壳体", 60, ["P"]),
            _sup("s2", "阀体供应商"), _inv("i_body", "阀体仓"), _proc("p2", "阀体", 60, ["P"]),
            _proc("p3", "装配", 100, ["P"], ntype="assembly_process"),
            _inv("i_fg", "成品仓"), _cust(),
        ],
        "edges": [
            _edge("e1", "s1", "i_shell"), _edge("e2", "i_shell", "p1"),
            _edge("e3", "p1", "p3", bom=2.0),
            _edge("e4", "s2", "i_body"), _edge("e5", "i_body", "p2"),
            _edge("e6", "p2", "p3", bom=1.0),
            _edge("e7", "p3", "i_fg"), _edge("e8", "i_fg", "c"),
        ],
    }


def graph_a() -> dict:
    """单线串行：P1/P2 各 480 件/天，需求 240。"""
    return {
        "nodes": [
            _sup("s", "供应商"), _inv("i1", "原料仓"), _proc("p1", "P1", 60, ["P"]),
            _inv("i2", "在制品"), _proc("p2", "P2", 60, ["P"]),
            _inv("i3", "成品仓"), _cust(),
        ],
        "edges": [
            _edge("e1", "s", "i1"), _edge("e2", "i1", "p1"), _edge("e3", "p1", "i2"),
            _edge("e4", "i2", "p2"), _edge("e5", "p2", "i3"), _edge("e6", "i3", "c"),
        ],
    }


def graph_shared(a_demand: float, b_demand: float) -> dict:
    """两品种共用一台瓶颈设备（产能 300 件/天），各自专用前道产能充足。"""
    return {
        "nodes": [
            _sup("sa", "供应商A"), _proc("pa", "PA", 40, ["A"]),
            _sup("sb", "供应商B"), _proc("pb", "PB", 40, ["B"]),
            _proc("shared", "共用瓶颈", 96, ["A", "B"]),
            _cust(),
        ],
        "edges": [
            _edge("e1", "sa", "pa"), _edge("e2", "pa", "shared"),
            _edge("e3", "sb", "pb"), _edge("e4", "pb", "shared"),
            _edge("e5", "shared", "c"),
        ],
    }


def graph_plan(shell_machines: int) -> dict:
    """方案对比用例：A 专用支路 480、需求 600；B 走 2:1 合流、需求 300。

    壳体支路机台数决定 B 的上限：1 台 → 480 件/天（折算 240 件 B）；2 台 → 960（折算 480）。
    """
    shell = _proc("pb1", "PB1-壳体", 60, ["B"])
    shell["data"]["machines"] = shell_machines
    return {
        "nodes": [
            _sup("sa", "供应商A"), _inv("ia", "A原料"), _proc("pa", "PA-专用", 60, ["A"]),
            _sup("sb1", "供应商B1"), _inv("ib1", "B1原料"), shell,
            _sup("sb2", "供应商B2"), _inv("ib2", "B2原料"), _proc("pb2", "PB2-阀体", 60, ["B"]),
            _proc("asm", "ASM-装配", 60, ["B"], ntype="assembly_process"),
            _inv("fg", "成品仓"), _cust(),
        ],
        "edges": [
            _edge("e1", "sa", "ia"), _edge("e2", "ia", "pa"), _edge("e3", "pa", "fg"),
            _edge("e4", "sb1", "ib1"), _edge("e5", "ib1", "pb1"), _edge("e6", "pb1", "asm", bom=2.0),
            _edge("e7", "sb2", "ib2"), _edge("e8", "ib2", "pb2"), _edge("e9", "pb2", "asm", bom=1.0),
            _edge("e10", "asm", "fg"), _edge("e11", "fg", "c"),
        ],
    }


def graph_combo(asm_ct: float = 45) -> dict:
    """BOM 合流 + 多品种专用支路：PA-专用（仅 A，BOM 2）与 PB-专用（仅 B，BOM 1）合流到 ASM（承接 A/B）。

    需求 A=300、B=200；PA 480 件/天（折算 240 件 A）、PB 960 件/天、ASM 28800/asm_ct 件/天。
    """
    return {
        "nodes": [
            _sup("sa", "供应商A"), _inv("ia", "A原料"), _proc("pa", "PA-专用", 60, ["A"]),
            _sup("sb", "供应商B"), _inv("ib", "B原料"), _proc("pb", "PB-专用", 30, ["B"]),
            _proc("asm", "ASM-装配", asm_ct, ["A", "B"], ntype="assembly_process"),
            _inv("fg", "成品仓"), _cust(),
        ],
        "edges": [
            _edge("e1", "sa", "ia"), _edge("e2", "ia", "pa"), _edge("e3", "pa", "asm", bom=2.0),
            _edge("e4", "sb", "ib"), _edge("e5", "ib", "pb"), _edge("e6", "pb", "asm", bom=1.0),
            _edge("e7", "asm", "fg"), _edge("e8", "fg", "c"),
        ],
    }


def test_case_h_deliverable_is_not_overestimated():
    """案例 H：旧口径 300 高估 100%，可交付量应为 150 且不产生瓶颈约束。"""
    kpi = _static(graph_h(), 150.0, _products(100.0, 50.0))

    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(150.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(300.0, rel=1e-3)
    assert kpi.takt_attainment_pct == pytest.approx(100.0, abs=0.5)
    assert kpi.bottleneck_constraints == []

    by_name = _by_name(kpi)
    assert by_name["A"].attainable == pytest.approx(100.0)
    assert by_name["B"].attainable == pytest.approx(50.0)
    assert by_name["A"].fill_rate_pct == pytest.approx(100.0)
    assert by_name["B"].fill_rate_pct == pytest.approx(100.0)
    assert by_name["A"].gap == pytest.approx(0.0)

    res = _des(graph_h(), 150.0, _products(100.0, 50.0))
    assert res.static_capacity_basis == "demand_constrained"
    assert abs(res.customer_daily_shipments - 150.0) / 150.0 <= 0.05


def test_case_l_deliverable_and_bottleneck_attribution():
    """案例 L：旧口径 480 低估约 9%，可交付量应为 530，瓶颈归属 PA1/PA2 且只卡 A。"""
    kpi = _static(graph_l(), 950.0, _products(900.0, 50.0))

    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(530.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(480.0, rel=1e-3)

    by_name = _by_name(kpi)
    assert by_name["A"].attainable == pytest.approx(480.0, rel=1e-3)
    assert by_name["A"].fill_rate_pct == pytest.approx(53.33, abs=0.1)
    assert by_name["A"].gap == pytest.approx(420.0, rel=1e-3)
    assert set(by_name["A"].binding_labels) == {"PA1", "PA2"}
    assert by_name["B"].attainable == pytest.approx(50.0)
    assert by_name["B"].fill_rate_pct == pytest.approx(100.0)
    assert by_name["B"].binding_labels == []

    for label in ("PA1", "PA2"):
        c = _constraint(kpi, label)
        assert c is not None
        assert c.products == ["A"]
        assert c.capacity_per_day == pytest.approx(480.0, rel=1e-3)
        assert c.required_per_day == pytest.approx(900.0, rel=1e-3)
        assert c.fill_rate_pct == pytest.approx(53.33, abs=0.1)

    res = _des(graph_l(), 950.0, _products(900.0, 50.0))
    assert abs(res.customer_daily_shipments - 530.0) / 530.0 <= 0.05
    sim_by_name = {m.product_name: m for m in res.product_metrics}
    # 欠交模型下按期满足率会被旧欠交挤占（到货优先补交），分品种对拍改用最终交付率
    assert sim_by_name["A"].final_delivery_rate_pct == pytest.approx(53.33, abs=3.0)
    assert sim_by_name["B"].final_delivery_rate_pct == pytest.approx(100.0, abs=3.0)


def test_case_c_bom_merge_deliverable_capped_by_demand():
    """案例 C：2:1 合流下可交付量封顶于需求 200，设备理论总产能 240 仅作诊断。"""
    kpi = _static(graph_c(), 200.0)

    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(200.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(240.0, rel=1e-3)
    assert kpi.bottleneck_constraints == []
    assert kpi.product_capacity[0].fill_rate_pct == pytest.approx(100.0)

    res = _des(graph_c(), 200.0)
    # 工序产出不受需求封顶（≈240），客户实发量贴合需求（≈200）
    assert res.avg_daily_throughput == pytest.approx(240.0, abs=12.0)
    assert abs(res.customer_daily_shipments - 200.0) / 200.0 <= 0.05


def test_case_a_single_product_capped_by_demand():
    """案例 A：单线产能 480、需求 240，主指标为 240，设备理论总产能 480 仅作诊断。"""
    kpi = _static(graph_a(), 240.0)

    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(240.0, rel=1e-3)
    assert kpi.unconstrained_daily_capacity == pytest.approx(480.0, rel=1e-3)
    assert len(kpi.product_capacity) == 1
    assert kpi.product_capacity[0].attainable == pytest.approx(240.0)


def test_shared_bottleneck_cuts_both_products_by_same_ratio():
    """共享瓶颈（产能 300，需求 300+100）：两品种同比例削减到 75%，不挑肥拣瘦。"""
    kpi = _static(graph_shared(300.0, 100.0), 400.0, _products(300.0, 100.0))

    assert kpi.theoretical_daily_capacity == pytest.approx(300.0, rel=1e-3)
    by_name = _by_name(kpi)
    assert by_name["A"].attainable == pytest.approx(225.0, rel=1e-3)
    assert by_name["B"].attainable == pytest.approx(75.0, rel=1e-3)
    assert by_name["A"].fill_rate_pct == pytest.approx(75.0, abs=0.1)
    assert by_name["B"].fill_rate_pct == pytest.approx(75.0, abs=0.1)

    c = _constraint(kpi, "共用瓶颈")
    assert c is not None
    assert set(c.products) == {"A", "B"}
    assert c.fill_rate_pct == pytest.approx(75.0, abs=0.1)
    assert c.required_per_day == pytest.approx(400.0, rel=1e-3)


def test_product_without_feasible_path_reports_zero():
    """品种 B 在图上没有可行路径（唯一支路显式只承接 A）：可交付 0 并给出说明。"""
    graph = {
        "nodes": [
            _sup("s", "供应商"),
            _proc("pa", "PA-专用", 60, ["A"]),
            _cust(),
        ],
        "edges": [_edge("e1", "s", "pa"), _edge("e2", "pa", "c")],
    }
    kpi = _static(graph, 400.0, _products(300.0, 100.0))

    by_name = _by_name(kpi)
    assert by_name["A"].attainable == pytest.approx(300.0)
    assert by_name["B"].attainable == pytest.approx(0.0)
    assert by_name["B"].gap == pytest.approx(100.0)
    assert by_name["B"].note == "无可行路径"
    assert kpi.theoretical_daily_capacity == pytest.approx(300.0, rel=1e-3)


def test_two_plans_ranking_matches_des():
    """同图两方案：壳体支路加机台后 B 不再被卡，可交付量与 DES 实发量的排序一致。"""
    products = _products(600.0, 300.0)
    base = _static(graph_plan(1), 900.0, products)
    improved = _static(graph_plan(2), 900.0, products)

    assert base.theoretical_daily_capacity == pytest.approx(720.0, rel=1e-3)
    assert improved.theoretical_daily_capacity == pytest.approx(780.0, rel=1e-3)
    assert improved.theoretical_daily_capacity > base.theoretical_daily_capacity

    base_by_name = _by_name(base)
    improved_by_name = _by_name(improved)
    assert base_by_name["A"].attainable == pytest.approx(480.0, rel=1e-3)
    assert base_by_name["B"].attainable == pytest.approx(240.0, rel=1e-3)
    assert base_by_name["B"].fill_rate_pct == pytest.approx(80.0, abs=0.1)
    assert improved_by_name["B"].attainable == pytest.approx(300.0, rel=1e-3)
    assert improved_by_name["B"].fill_rate_pct == pytest.approx(100.0, abs=0.1)
    assert set(base_by_name["B"].binding_labels) == {"PA-专用", "PB1-壳体"}
    assert improved_by_name["B"].binding_labels == []

    base_res = _des(graph_plan(1), 900.0, products)
    improved_res = _des(graph_plan(2), 900.0, products)
    assert abs(base_res.customer_daily_shipments - 720.0) / 720.0 <= 0.05
    assert abs(improved_res.customer_daily_shipments - 780.0) / 780.0 <= 0.05
    assert improved_res.customer_daily_shipments > base_res.customer_daily_shipments


def test_case_i_bom_merge_with_dedicated_branches():
    """案例 I：装配的各输入支路承接不同品种时，静态与 DES 都按品种确定齐料范围。

    A 只需 PA 支路 2 件、B 只需 PB 支路 1 件；静态可交付 440（A 240 受 PA 约束、B 200），
    DES 实发量应贴合 440，且 B 不再被 A 的专用支路卡死。
    """
    products = _products(300.0, 200.0)
    kpi = _static(graph_combo(), 500.0, products)

    assert kpi.capacity_basis == "demand_constrained"
    assert kpi.theoretical_daily_capacity == pytest.approx(440.0, rel=1e-3)
    by_name = _by_name(kpi)
    assert by_name["A"].attainable == pytest.approx(240.0, rel=1e-3)
    assert by_name["A"].fill_rate_pct == pytest.approx(80.0, abs=0.1)
    assert set(by_name["A"].binding_labels) == {"PA-专用"}
    assert by_name["B"].attainable == pytest.approx(200.0, rel=1e-3)
    assert by_name["B"].fill_rate_pct == pytest.approx(100.0)
    assert by_name["B"].binding_labels == []

    res = _des(graph_combo(), 500.0, products)
    assert abs(res.customer_daily_shipments - 440.0) / 440.0 <= 0.05
    sim_by_name = {m.product_name: m for m in res.product_metrics}
    assert sim_by_name["A"].final_delivery_rate_pct == pytest.approx(80.0, abs=3.0)
    assert sim_by_name["B"].final_delivery_rate_pct == pytest.approx(100.0, abs=3.0)


def test_case_i_assembly_bottleneck_cuts_both_products_by_same_ratio():
    """案例 I 变体：共享装配成为瓶颈（320 件/天）时，DES 按需求比例轮转，与静态同比例削减一致。"""
    products = _products(300.0, 200.0)
    kpi = _static(graph_combo(asm_ct=90), 500.0, products)

    assert kpi.theoretical_daily_capacity == pytest.approx(320.0, rel=1e-3)
    by_name = _by_name(kpi)
    assert by_name["A"].attainable == pytest.approx(192.0, rel=1e-3)
    assert by_name["B"].attainable == pytest.approx(128.0, rel=1e-3)
    assert by_name["A"].fill_rate_pct == pytest.approx(64.0, abs=0.1)
    assert by_name["B"].fill_rate_pct == pytest.approx(64.0, abs=0.1)

    res = _des(graph_combo(asm_ct=90), 500.0, products)
    assert abs(res.customer_daily_shipments - 320.0) / 320.0 <= 0.05
    sim_by_name = {m.product_name: m for m in res.product_metrics}
    assert sim_by_name["A"].final_delivery_rate_pct == pytest.approx(64.0, abs=3.0)
    assert sim_by_name["B"].final_delivery_rate_pct == pytest.approx(64.0, abs=3.0)


def test_deliverable_is_deterministic():
    products = _products(900.0, 50.0)
    first = _static(graph_l(), 950.0, products)
    second = _static(graph_l(), 950.0, products)
    assert first.theoretical_daily_capacity == second.theoretical_daily_capacity
    assert [(p.product_name, p.attainable, p.fill_rate_pct) for p in first.product_capacity] == [
        (p.product_name, p.attainable, p.fill_rate_pct) for p in second.product_capacity
    ]
    assert [(c.node_id, tuple(c.products)) for c in first.bottleneck_constraints] == [
        (c.node_id, tuple(c.products)) for c in second.bottleneck_constraints
    ]


def test_stored_sim_result_without_basis_fields_is_marked_legacy():
    """P0-5 之前保存的仿真记录缺少口径字段：读取时标记为 legacy，避免与新口径结果并列比较。"""
    from backend.routes import _load_stored_sim_result

    raw = _des(graph_h(), 150.0, _products(100.0, 50.0), sim_days=5.0).model_dump()
    assert raw["static_capacity_basis"] == "demand_constrained"

    raw.pop("static_capacity_basis")
    raw.pop("on_time_delivery_basis", None)
    loaded = _load_stored_sim_result(raw)
    assert loaded.static_capacity_basis == "legacy"
    assert loaded.on_time_delivery_basis == "legacy"

    raw["static_capacity_basis"] = "demand_constrained"
    assert _load_stored_sim_result(raw).static_capacity_basis == "demand_constrained"
