"""工厂物理学（Factory Physics）V1.1 黄金案例测试（G1–G6）。

覆盖 docs/factory-physics-dev-plan.md 第 5 节 T1.3 的六个黄金案例，以及
当前 WIP 基准点公式、静态口径、自定义区间回退 / 显式子区间与 REST 接口。
"""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app import create_app
from backend.factory_physics import (
    FLOW_BASIS_CURRENT,
    build_benchmark_curves,
    compute_flow_diagnostics,
    default_wip_sweep_points,
    evaluate_at_wip,
    manufacturing_boundary_buffer_ids,
    run_wip_sweep_experiment,
)
from backend.field_capture import build_skeleton_graph
from backend.kpi_engine import calculate_vsm_kpis, vut_queue_sec
from backend.routes import _load_stored_sim_result
from backend.schemas import (
    FieldCapturePayload,
    FieldCardIn,
    ProductOut,
    SimulationConfigIn,
    VsmGraph,
    WipSweepRequest,
    normalize_wip_sweep_points,
    validate_wip_sweep_sim_config,
)
from backend.seed import build_multiproduct_branch_graph
from backend.sim_engine import SimulationCancelledError, run_discrete_simulation

AVAIL = 28800.0


# ---------- 图谱构造 ----------


def _edge(eid: str, s: str, t: str, bom: float | None = None) -> dict:
    data: dict[str, Any] = {"flowKind": "push"}
    if bom is not None:
        data["bomMultiplier"] = bom
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": data}


def _supplier(nid: str = "sup", y: float = 0.0, batch: float = 100.0) -> dict:
    return {
        "id": nid,
        "type": "supplier",
        "position": {"x": 0, "y": y},
        "data": {"label": nid, "deliveryFrequencyDays": 1, "batchSize": batch, "reliabilityPct": 100},
    }


def _customer(nid: str = "cust", demand: float = 0.0, y: float = 0.0) -> dict:
    return {
        "id": nid,
        "type": "customer",
        "position": {"x": 1000, "y": y},
        "data": {"label": nid, "dailyDemand": demand},
    }


def _process(
    nid: str, ct: float, machines: int = 1, y: float = 0.0, ntype: str = "process"
) -> dict:
    return {
        "id": nid,
        "type": ntype,
        "position": {"x": 100, "y": y},
        "data": {
            "label": nid,
            "cycleTimeSec": ct,
            "changeoverTimeSec": 0,
            "batchSize": 1,
            "machines": machines,
            "operators": 0,
            "uptimePct": 100,
            "yieldPct": 100,
            "isValueAdding": True,
            "exitStrategy": "first_free",
        },
    }


def _buffer(nid: str, qty: float, y: float = 0.0) -> dict:
    return {
        "id": nid,
        "type": "inventory",
        "position": {"x": 150, "y": y},
        "data": {"label": nid, "quantity": qty},
    }


def _serial_line(
    cts: list[float],
    machines: list[int] | None = None,
    buffer_qty: float | dict[str, float] = 0.0,
) -> VsmGraph:
    """供应商 → 工序 → 中间缓冲 → … → 末工序 → 客户 的串联线。"""
    machines = machines or [1] * len(cts)
    nodes: list[dict] = [_supplier()]
    edges: list[dict] = []
    prev = "sup"
    for i, ct in enumerate(cts, start=1):
        pid = f"p{i}"
        nodes.append(_process(pid, ct, machines[i - 1]))
        edges.append(_edge(f"e-{prev}-{pid}", prev, pid))
        prev = pid
        if i < len(cts):
            bid = f"b{i}"
            qty = buffer_qty.get(bid, 0.0) if isinstance(buffer_qty, dict) else buffer_qty
            nodes.append(_buffer(bid, qty))
            edges.append(_edge(f"e-{pid}-{bid}", pid, bid))
            prev = bid
    nodes.append(_customer())
    edges.append(_edge("e-last-cust", prev, "cust"))
    return VsmGraph.model_validate({"nodes": nodes, "edges": edges})


def _cfg(sim_days: float = 20.0, warmup_days: float = 3.0, replications: int = 5) -> SimulationConfigIn:
    """确定性配置：零波动、无故障、无返工。"""
    return SimulationConfigIn(
        sim_days=sim_days,
        warmup_days=warmup_days,
        replications=replications,
        base_seed=42,
        ct_cv=0.0,
        enable_breakdowns=False,
        enable_rework=False,
    )


def _g3_products() -> list[ProductOut]:
    return [
        ProductOut(id="p-a", project_id="mp", name="Raw_A", sku_code="RAW-A", daily_demand=900.0, mix_ratio=0.9),
        ProductOut(id="p-b", project_id="mp", name="Raw_B", sku_code="RAW-B", daily_demand=50.0, mix_ratio=0.05),
        ProductOut(id="p-c", project_id="mp", name="Raw_C", sku_code="RAW-C", daily_demand=50.0, mix_ratio=0.05),
    ]


def _g5_graph() -> VsmGraph:
    """2:1 装配合流：每件成品消耗 2 件壳体 + 1 件阀体，装配 288 件/天。"""
    nodes = [
        _supplier("sup-shell", y=0),
        _supplier("sup-valve", y=200),
        _buffer("b-shell", 0, y=0),
        _buffer("b-valve", 0, y=200),
        _process("p-shell", 60, y=0),
        _process("p-prep", 60, y=0),
        _process("p-valve", 60, y=200),
        _process("p-asm", 100, y=100, ntype="assembly_process"),
        _process("p-pack", 60, y=100),
        _process("p-label", 60, y=100),
        _customer(y=100),
    ]
    edges = [
        _edge("e1", "sup-shell", "b-shell"),
        _edge("e2", "b-shell", "p-shell"),
        _edge("e3", "p-shell", "p-prep"),
        _edge("e4", "p-prep", "p-asm", bom=2),
        _edge("e5", "sup-valve", "b-valve"),
        _edge("e6", "b-valve", "p-valve"),
        _edge("e7", "p-valve", "p-asm", bom=1),
        _edge("e8", "p-asm", "p-pack"),
        _edge("e9", "p-pack", "p-label"),
        _edge("e10", "p-label", "cust"),
    ]
    return VsmGraph.model_validate({"nodes": nodes, "edges": edges})


# ---------- G1：5 道工序、零波动、需求恰好等于产能 ----------


def test_g1_static_t0_rb_w0():
    graph = _serial_line([360] * 5)
    d = compute_flow_diagnostics(graph, 80.0, AVAIL)

    assert d.boundary == "manufacturing"
    assert d.data_source_mode == "static_estimate"
    assert d.core.t0_eff_days == pytest.approx(0.0625)
    assert d.core.rb_per_day == pytest.approx(80.0)
    assert d.core.w0_units == pytest.approx(5.0)
    assert d.core.t0_basis == "single_path"
    assert d.core.rb_basis == "network_max_flow"
    assert d.applicability.level == "high"


def test_g1_des_boundary_aligned_wip():
    graph = _serial_line([360] * 5)
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg())

    assert sim.flow_metrics_basis == FLOW_BASIS_CURRENT
    mfg = sim.flow_boundaries["manufacturing"]
    assert mfg.wip_buffer_avg == pytest.approx(0.0, abs=0.2)
    assert mfg.wip_in_process_avg == pytest.approx(5.0, abs=0.2)
    assert mfg.wip_total_avg == pytest.approx(5.0, abs=0.2)
    assert mfg.lead_time_basis == "observed"
    # 历史口径字段不变：avg_wip_units 仍只统计缓冲排队（含原料入口与成品缓冲），在机件单列
    assert sim.in_process_avg_wip_units == pytest.approx(5.0, abs=0.2)
    assert sim.system_avg_wip_units == pytest.approx(
        sim.avg_wip_units + sim.in_process_avg_wip_units, abs=0.06
    )
    # 交付边界覆盖全图缓冲 + 全部在机件
    dlv = sim.flow_boundaries["delivery"]
    assert dlv.wip_total_avg == pytest.approx(dlv.wip_buffer_avg + dlv.wip_in_process_avg, abs=1e-6)
    assert dlv.wip_buffer_avg > mfg.wip_buffer_avg


def test_g1_littles_law_consistent():
    graph = _serial_line([360] * 5)
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg())
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim)

    assert d.data_source_mode == "simulation"
    assert d.littles_law.status == "consistent"
    assert d.littles_law.relative_error_pct is not None
    assert d.littles_law.relative_error_pct < 3.0
    assert d.core.wip_in_process_units == pytest.approx(5.0, abs=0.2)
    assert d.core.wip_buffer_units == pytest.approx(0.0, abs=0.2)
    assert d.core.th_per_day == pytest.approx(80.0, rel=0.03)
    assert d.benchmark_at_current_wip is not None


# ---------- G2：瓶颈工序 2 台并行机 ----------


def _g2_graph() -> VsmGraph:
    # 瓶颈 p3：ct=600s × 2 台 = 96 件/天；其余工序 ct=300s 单机同为 96 件/天
    return _serial_line([300, 300, 600, 300, 300], machines=[1, 1, 2, 1, 1])


def test_g2_parallel_machines_do_not_divide_t0():
    graph = _g2_graph()
    kpis = calculate_vsm_kpis(graph, 96.0, AVAIL)
    bn = next(p for p in kpis.process_metrics if p.node_id == "p3")
    assert bn.daily_capacity == pytest.approx(96.0)
    assert bn.effective_cycle_sec == pytest.approx(300.0)

    d = compute_flow_diagnostics(graph, 96.0, AVAIL)
    assert d.core.rb_per_day == pytest.approx(96.0)
    # T0 含完整的 600s（不除机台数）
    assert d.core.t0_eff_days == pytest.approx((4 * 300 + 600) / AVAIL)
    assert d.core.t0_net_days == pytest.approx((4 * 300 + 600) / AVAIL)
    assert d.core.w0_units == pytest.approx(6.0)


def test_g2_des_in_process_counts_parallel_machines():
    graph = _g2_graph()
    sim = run_discrete_simulation(graph, 96.0, AVAIL, _cfg())
    mfg = sim.flow_boundaries["manufacturing"]
    assert mfg.wip_in_process_avg == pytest.approx(6.0, abs=0.3)

    d = compute_flow_diagnostics(graph, 96.0, AVAIL, simulation=sim)
    assert d.littles_law.status == "consistent"
    assert d.core.wip_in_process_units == pytest.approx(6.0, abs=0.3)


# ---------- G3：多品种专用支路（900 / 50 / 50，A 专用产能 480） ----------


def test_g3_multi_product_rb_is_fixed_mix_ceiling():
    graph = VsmGraph.model_validate(build_multiproduct_branch_graph())
    d = compute_flow_diagnostics(graph, 1000.0, AVAIL, products=_g3_products())
    c = d.core

    assert c.customer_demand_per_day == pytest.approx(1000.0)
    assert c.demand_constrained_deliverable_per_day == pytest.approx(580.0)
    assert c.unconstrained_capacity_per_day == pytest.approx(1080.0)
    # r_b = λmax × D = 480 / 900 × 1000 = 533.3，既不是可交付量也不是设备总产能
    assert c.rb_per_day == pytest.approx(533.3, abs=0.5)
    assert abs(c.rb_per_day - 580.0) > 10.0
    assert abs(c.rb_per_day - 1080.0) > 10.0
    assert c.rb_basis == "mix_fixed_ratio"
    assert c.t0_basis == "demand_weighted_mix"
    assert "product_mix_bottleneck" in {f.code for f in d.findings}


# ---------- G4：高期初库存 + 超负荷投料（非稳态） ----------


def test_g4_transient_drift_triggers_non_steady_diverging():
    # p1 为瓶颈 80 件/天，其余 160 件/天；需求 120 → p1 静态负荷 150%
    graph = _serial_line([360, 180, 180, 180, 180], buffer_qty={"b1": 2000.0})
    sim = run_discrete_simulation(graph, 120.0, AVAIL, _cfg())
    d = compute_flow_diagnostics(graph, 120.0, AVAIL, simulation=sim)

    assert d.littles_law.status == "transient_drift"
    assert d.littles_law.wip_window_start is not None
    assert d.littles_law.wip_window_end is not None
    assert d.littles_law.wip_window_end < d.littles_law.wip_window_start
    codes = {f.code for f in d.findings}
    assert "non_steady_diverging" in codes


# ---------- G5：2:1 装配合流（restricted，不输出串联曲线） ----------


def test_g5_assembly_merge_is_restricted():
    d = compute_flow_diagnostics(_g5_graph(), 200.0, AVAIL)

    assert d.applicability.level == "restricted"
    assert d.applicability.reasons
    assert d.applicability.suggested_subrange is not None
    assert len(d.applicability.suggested_subrange) == 2
    assert d.curves == []
    assert d.benchmark_at_current_wip is None
    assert d.core.rb_basis == "min_fallback"
    # min_fallback：各工序按成品折算后的日产能最小值（壳体支路 480 ÷ 2 = 240）
    assert d.core.rb_per_day == pytest.approx(240.0)
    assert d.core.t0_basis == "critical_path"
    assert d.unit_basis_note == "按 BOM 折算成品等价件"

    # 受限口径下只有 force_curves 才给当前 WIP 的基准点与三条基准曲线
    forced = compute_flow_diagnostics(_g5_graph(), 200.0, AVAIL, force_curves=True)
    assert forced.benchmark_at_current_wip is not None
    assert 40 <= len(forced.curves) <= 60


# ---------- G6：缺新字段的历史仿真 JSON ----------


def test_g6_legacy_json_backward_compatible():
    graph = _serial_line([360] * 5)
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=5.0, warmup_days=1.0, replications=1))
    raw = json.loads(sim.model_dump_json())
    for key in (
        "flow_metrics_basis",
        "lead_time_basis",
        "system_avg_wip_units",
        "in_process_avg_wip_units",
        "flow_boundaries",
    ):
        raw.pop(key, None)
    for pm in raw.get("process_metrics", []):
        pm.pop("avg_in_process_wip", None)

    legacy = _load_stored_sim_result(raw)
    assert legacy.flow_metrics_basis == "legacy_buffer_only"
    assert legacy.lead_time_basis == "legacy"
    assert legacy.flow_boundaries == {}

    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=legacy)
    assert d.data_source_mode == "simulation"
    assert d.littles_law.status == "skipped_legacy_sim"
    assert d.core.wip_units == pytest.approx(legacy.avg_wip_units, abs=0.01)


# ---------- 基准点公式、静态口径与边界切换 ----------


def test_evaluate_at_wip_matches_doc_formulas():
    vals = evaluate_at_wip(rb_per_day=10.0, t0_days=0.5, wip_units=20.0)
    assert vals["th_best"] == pytest.approx(10.0)
    assert vals["ct_best_days"] == pytest.approx(2.0)
    assert vals["th_pwc"] == pytest.approx(8.33, abs=0.01)
    assert vals["ct_pwc_days"] == pytest.approx(2.4)
    assert vals["th_worst"] == pytest.approx(2.0)
    assert vals["ct_worst_days"] == pytest.approx(10.0)


def test_static_mode_skips_littles_law():
    graph = _serial_line([360] * 5, buffer_qty=100.0)
    d = compute_flow_diagnostics(graph, 80.0, AVAIL)

    assert d.data_source_mode == "static_estimate"
    assert d.littles_law.status == "skipped_static"
    assert d.simulation_run_id is None
    # V1.1.1：静态口径的在机件按「吞吐 × 原始流程时间」推算（80 件/天 × 5 台 × 360 秒），
    # 流动时间 = 原始流程时间 + 缓冲排队时间，不再出现「在机件为 0、流动时间为 0」的物理矛盾
    assert d.core.wip_buffer_units == pytest.approx(400.0)
    assert d.core.wip_in_process_units == pytest.approx(5.0)
    assert d.core.wip_units == pytest.approx(405.0)
    assert d.core.in_process_basis == "static_estimate"
    assert d.core.ct_days == pytest.approx(5 * 360 / AVAIL + 400.0 / 80.0)
    assert d.core.ct_p95_days is None
    assert d.core.static_estimate_note
    assert d.flow_balance.status == "skipped_static"
    assert d.benchmark_at_current_wip is not None
    assert d.benchmark_at_current_wip.position_level == "near"


def test_custom_range_falls_back_to_manufacturing():
    graph = _serial_line([360] * 5)
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, boundary="custom_range")

    assert d.boundary == "manufacturing"
    assert d.boundary_fallback_reason


def test_explicit_subrange_and_invalid_ids():
    graph = _serial_line([360] * 5)
    d = compute_flow_diagnostics(
        graph, 80.0, AVAIL, boundary="custom_range", subrange_start_id="p2", subrange_end_id="p4"
    )
    assert d.boundary == "custom_range"
    assert d.boundary_fallback_reason is None
    assert d.core.t0_eff_days == pytest.approx(3 * 360 / AVAIL)
    assert d.core.rb_per_day == pytest.approx(80.0)

    with pytest.raises(ValueError):
        compute_flow_diagnostics(
            graph, 80.0, AVAIL, boundary="custom_range", subrange_start_id="p2", subrange_end_id="nope"
        )


# ---------- REST 接口 ----------


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_vsm.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_flow_diagnostics_api(client: TestClient):
    projects = client.get("/api/projects").json()
    alt_id = projects[0]["alternatives"][0]["id"]

    # 无仿真记录 → 静态估算
    r = client.post(f"/api/alternatives/{alt_id}/flow-diagnostics", json={"boundary": "manufacturing"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["data_source_mode"] == "static_estimate"
    assert body["littles_law"]["status"] == "skipped_static"
    assert body["core"]["rb_per_day"] > 0
    assert body["core"]["w0_units"] > 0
    # T2.1：适用性门禁通过时返回三条基准曲线采样点（40–60 点、严格递增、含 W0 与当前在制品插点）；
    # 受限口径默认仍为 []（见 G5）
    assert body["applicability"]["level"] in {"high", "reference"}
    assert 40 <= len(body["curves"]) <= 60
    curve_wips = [p["wip"] for p in body["curves"]]
    assert all(curve_wips[i] < curve_wips[i + 1] for i in range(len(curve_wips) - 1))
    assert any(abs(w - body["core"]["w0_units"]) < 1e-6 for w in curve_wips)
    assert any(abs(w - max(1.0, body["core"]["wip_units"])) < 1e-6 for w in curve_wips)

    # 跑一次仿真后自动关联最新记录
    sim = client.post(
        f"/api/alternatives/{alt_id}/simulate",
        json={"sim_days": 6, "warmup_days": 1, "replications": 2, "base_seed": 42},
    )
    assert sim.status_code == 201, sim.text
    run_id = sim.json()["id"]

    r2 = client.post(f"/api/alternatives/{alt_id}/flow-diagnostics", json={"boundary": "delivery"})
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["data_source_mode"] == "simulation"
    assert b2["simulation_run_id"] == run_id
    assert b2["boundary"] == "delivery"
    assert b2["littles_law"]["status"] in {
        "consistent",
        "transient_drift",
        "inconsistent",
        "skipped_inferred_ct",
        # T1.14：流动时间样本覆盖率过低且无在制品漂移直接证据时，不得给出稳态结论
        "insufficient_evidence",
    }
    if b2["littles_law"]["status"] == "insufficient_evidence":
        assert b2["littles_law"]["conclusion_reliable"] is False
        assert b2["littles_law"]["evidence_quality"] in {"limited", "none"}

    # 显式指定不存在的仿真记录 → 404
    r3 = client.post(f"/api/alternatives/{alt_id}/flow-diagnostics", json={"simulation_run_id": "nope"})
    assert r3.status_code == 404

    # 子区间节点不在物料流中 → 400
    r4 = client.post(
        f"/api/alternatives/{alt_id}/flow-diagnostics",
        json={"boundary": "custom_range", "subrange_start_id": "proc-weld", "subrange_end_id": "nope"},
    )
    assert r4.status_code == 400


# ---------- V1.2 T2.3：数学黄金案例 G17–G19 ----------


def test_g17_three_curves_exact_values():
    """G17：r_b = 10 件/h、T0 = 0.5 h、W0 = 5、WIP = 20 的三曲线数值精确核验。"""
    rb_per_day = 10.0 * 24.0  # 10 件/h
    t0_days = 0.5 / 24.0  # 0.5 h
    assert rb_per_day * t0_days == pytest.approx(5.0)  # W0 = 5

    vals = evaluate_at_wip(rb_per_day, t0_days, 20.0)
    # Best：TH = 10.00 件/h，CT = 2.00 h
    assert vals["th_best"] / 24.0 == pytest.approx(10.0)
    assert vals["ct_best_days"] * 24.0 == pytest.approx(2.0)
    # PWC：TH = 8.33 ± 0.01 件/h，CT = 2.40 ± 0.01 h
    assert abs(vals["th_pwc"] / 24.0 - 8.33) < 0.01
    assert abs(vals["ct_pwc_days"] * 24.0 - 2.40) < 0.01
    # Worst：TH = 2.00 件/h，CT = 10.00 h
    assert vals["th_worst"] / 24.0 == pytest.approx(2.0)
    assert vals["ct_worst_days"] * 24.0 == pytest.approx(10.0)

    # T2.1：曲线在当前在制品处强制插点，数值与公式一致
    points = {round(p.wip, 6): p for p in build_benchmark_curves(rb_per_day, t0_days, 20.0)}
    at_wip = points[20.0]
    assert at_wip.th_best / 24.0 == pytest.approx(10.0)
    assert at_wip.ct_best_days * 24.0 == pytest.approx(2.0)
    assert at_wip.ct_pwc_days * 24.0 == pytest.approx(2.40, abs=0.01)


def test_g18_vut_single_and_multi_machine():
    """G18：单机 VUT 精确核验（3.75 / 10.0 / 22.5 / 47.5 分钟）；多机台显著更小且随利用率单调。"""
    te_sec = 600.0  # 10 分钟
    for u, minutes in ((0.6, 3.75), (0.8, 10.0), (0.9, 22.5), (0.95, 47.5)):
        q = vut_queue_sec(0.5, 0.5, u, 1, te_sec)
        assert q is not None
        assert abs(q / 60.0 - minutes) < 0.01

    prev_single = prev_multi = 0.0
    for u in (0.5, 0.6, 0.7, 0.8, 0.9, 0.95):
        q_single = vut_queue_sec(0.5, 0.5, u, 1, te_sec)
        q_multi = vut_queue_sec(0.5, 0.5, u, 2, te_sec)
        assert q_single is not None and q_multi is not None
        assert q_multi < q_single
        assert q_single > prev_single
        assert q_multi > prev_multi
        prev_single, prev_multi = q_single, q_multi

    # 利用率 ≥ 99%：稳态公式发散，不给估算
    assert vut_queue_sec(0.5, 0.5, 0.99, 1, te_sec) is None


def test_g19_stopwatch_samples_cv0():
    """G19：现场秒表样本自动算 CV_0（field_capture 导入 → 流动诊断）。"""
    payload = FieldCapturePayload(
        factoryName="测试工厂",
        productFamily="壳体",
        cards=[
            FieldCardIn(
                id="c1",
                kind="process",
                name="机加工",
                ctSamplesSec=[10, 12, 8, 14, 6],
                machines=1,
                operators=1,
            )
        ],
    )
    graph, card_map = build_skeleton_graph(payload)
    node_id = card_map["c1"]
    node = next(n for n in graph.nodes if n.id == node_id)
    assert node.data["fieldCtSamplesSec"] == [10.0, 12.0, 8.0, 14.0, 6.0]

    d = compute_flow_diagnostics(graph, 400.0, AVAIL)
    row = next(r for r in d.process_variability if r.node_id == node_id)
    assert row.cv0_source == "stopwatch_samples"
    assert row.cv0_sample_count == 5
    samples = [10.0, 12.0, 8.0, 14.0, 6.0]
    mean = sum(samples) / len(samples)
    expected = math.sqrt(sum((x - mean) ** 2 for x in samples) / (len(samples) - 1)) / mean
    assert row.cv0 == pytest.approx(expected, abs=1e-6)
    assert row.cv0 == pytest.approx(0.316, abs=1e-3)


# ---------- V1.2 T2.2 行为：实测 vs 静态回退、样本下限、发散保护与新诊断 ----------


def test_t22_des_online_cv_and_static_fallback():
    """有仿真：CV_a 取实测值、CV_0 回退到该次仿真配置；无仿真：走 linking equation。"""
    graph = _serial_line([600.0, 900.0])
    cfg = _cfg(sim_days=20.0, warmup_days=3.0, replications=2)
    cfg.ct_cv = 0.3
    sim = run_discrete_simulation(graph, 80.0, AVAIL, cfg)
    by_id = {p.node_id: p for p in sim.process_metrics}
    assert by_id["p1"].sim_cv_e is not None and by_id["p1"].sim_cv_e > 0
    assert by_id["p2"].sim_cv_a is not None and by_id["p2"].sim_cv_a > 0
    assert by_id["p2"].sim_cv_d is not None and by_id["p2"].sim_cv_d > 0

    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim, simulation_config=cfg)
    rows = {r.node_id: r for r in d.process_variability}
    assert rows["p2"].cv_a_source == "simulation"
    assert rows["p2"].cv_a == pytest.approx(rows["p2"].sim_cv_a, abs=1e-6)
    assert rows["p1"].cv0_source == "global_default"
    assert rows["p1"].cv0 == pytest.approx(0.3, abs=1e-6)
    # 无故障、无换型：解析 CV_e 等于 CV_0，另两项分解为 0
    assert rows["p1"].cv_e == pytest.approx(0.3, abs=1e-6)
    assert set(rows["p1"].cv_e_breakdown) == {"cv0_sq", "breakdown_sq", "changeover_sq"}
    assert rows["p1"].cv_e_breakdown["breakdown_sq"] == 0.0
    assert rows["p1"].cv_e_breakdown["changeover_sq"] == 0.0

    static = compute_flow_diagnostics(graph, 80.0, AVAIL)
    srows = {r.node_id: r for r in static.process_variability}
    assert srows["p1"].cv_a_source == "static_first_process"
    assert srows["p1"].cv_a == pytest.approx(0.5, abs=1e-6)
    assert srows["p2"].cv_a_source == "static_linking"
    assert srows["p1"].sim_cv_a is None and srows["p1"].sim_cv_e is None
    assert srows["p1"].cv0_source == "global_default"
    assert srows["p1"].cv0 == pytest.approx(0.10, abs=1e-6)


def test_t22_cv_sample_floor_and_unstable_queue():
    """样本不足（n < 5）不输出 CV；利用率 ≥ 99% 标 queue_unstable 且不给排队估算。"""
    # 无供应商计划（无限入口）+ 每天 1 件：2 天内每台机最多 2 件，全部 CV 样本不足 5
    slow = VsmGraph.model_validate(
        {
            "nodes": [
                _buffer("b0", 0.0),
                _process("p1", 28800.0),
                _buffer("b1", 0.0),
                _process("p2", 28800.0),
                _customer("cust"),
            ],
            "edges": [
                _edge("e-b0-p1", "b0", "p1"),
                _edge("e-p1-b1", "p1", "b1"),
                _edge("e-b1-p2", "b1", "p2"),
                _edge("e-p2-cust", "p2", "cust"),
            ],
        }
    )
    cfg = _cfg(sim_days=2.0, warmup_days=0.0, replications=1)
    cfg.ct_cv = 0.3
    sim = run_discrete_simulation(slow, 80.0, AVAIL, cfg)
    by_id = {p.node_id: p for p in sim.process_metrics}
    for pid in ("p1", "p2"):
        assert by_id[pid].sim_cv_a is None
        assert by_id[pid].sim_cv_e is None
        assert by_id[pid].sim_cv_d is None

    # 静态过载：利用率 ≥ 99% 时不给排队估算
    overloaded = compute_flow_diagnostics(_serial_line([600.0, 900.0]), 80.0, AVAIL)
    assert overloaded.process_variability
    for row in overloaded.process_variability:
        assert row.utilization_pct >= 99.0
        assert row.queue_unstable is True
        assert row.estimated_queue_sec is None
        assert row.queue_share_pct == 0.0


def test_t22_variability_and_tail_risk_findings():
    """波动放大排队只命中高负荷工序；观测前置期 P95/平均 ≥ 1.8 时报长尾风险。"""
    graph = _serial_line([600.0, 900.0])
    p2 = next(n for n in graph.nodes if n.id == "p2")
    p2.data["processCtCv"] = 0.6
    d = compute_flow_diagnostics(graph, 28.8, AVAIL)
    rows = {r.node_id: r for r in d.process_variability}

    assert rows["p2"].cv0_source == "node_config"
    assert rows["p2"].cv0 == pytest.approx(0.6, abs=1e-6)
    assert rows["p2"].utilization_pct == pytest.approx(90.0, abs=0.5)
    assert rows["p2"].queue_unstable is False
    assert rows["p2"].estimated_queue_sec is not None
    assert rows["p2"].estimated_queue_sec / rows["p2"].te_sec >= 2.0
    assert rows["p1"].utilization_pct < 85.0

    amp = [f for f in d.findings if f.code == "variability_queue_amplification"]
    assert len(amp) == 1
    assert amp[0].related_node_ids == ["p2"]
    assert amp[0].severity == "warning"

    # 敏感度曲线：目标工序 = 排队估算最重者，且随利用率单调递增
    sens = d.utilization_sensitivity
    assert sens
    assert all(p.node_id == "p2" for p in sens)
    assert all(sens[i].estimated_queue_sec < sens[i + 1].estimated_queue_sec for i in range(len(sens) - 1))

    # 长尾风险：换型 + 故障使观测前置期分布右偏
    tail_graph = _serial_line([600.0, 900.0])
    for node in tail_graph.nodes:
        if node.id == "p2":
            node.data["changeoverTimeSec"] = 1800.0
            node.data["batchSize"] = 5.0
            node.data["uptimePct"] = 60.0
    cfg = _cfg(sim_days=20.0, warmup_days=3.0, replications=3)
    cfg.ct_cv = 0.5
    cfg.enable_breakdowns = True
    cfg.mttr_min = 240.0
    sim = run_discrete_simulation(tail_graph, 20.0, AVAIL, cfg)
    d2 = compute_flow_diagnostics(tail_graph, 20.0, AVAIL, simulation=sim, simulation_config=cfg)
    assert d2.core.ct_days and d2.core.ct_p95_days
    assert d2.core.ct_p95_days / d2.core.ct_days >= 1.8
    tail = [f for f in d2.findings if f.code == "lead_time_tail_risk"]
    assert len(tail) == 1
    assert tail[0].severity == "warning"
    assert tail[0].evidence["p95_to_avg_ratio"] >= 1.8


def test_t22_legacy_sim_has_no_measured_variability():
    """旧口径历史结果：没有实测 CV，波动性按静态推导，也不进入长尾诊断。"""
    graph = _serial_line([600.0, 900.0])
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=5.0, warmup_days=1.0, replications=1))
    raw = json.loads(sim.model_dump_json())
    for key in (
        "flow_metrics_basis",
        "lead_time_basis",
        "system_avg_wip_units",
        "in_process_avg_wip_units",
        "flow_boundaries",
    ):
        raw.pop(key, None)
    for pm in raw.get("process_metrics", []):
        pm.pop("avg_in_process_wip", None)
        pm.pop("sim_cv_a", None)
        pm.pop("sim_cv_e", None)
        pm.pop("sim_cv_d", None)

    legacy = _load_stored_sim_result(raw)
    assert legacy.lead_time_basis == "legacy"
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=legacy)
    assert d.process_variability
    for row in d.process_variability:
        assert row.sim_cv_a is None and row.sim_cv_e is None and row.sim_cv_d is None
        assert row.cv_a_source != "simulation"
    assert all(f.code != "lead_time_tail_risk" for f in d.findings)


# ---------- V1.3 T3.1：CONWIP 通行卡门控 ----------


def _conwip_cfg(cap: float | None = None, ct_cv: float = 0.0, **kw) -> SimulationConfigIn:
    """在确定性配置上打开 CONWIP 门控（cap=None 表示保持默认关闭）。"""
    cfg = _cfg(**kw)
    cfg.ct_cv = ct_cv
    if cap is not None:
        cfg.wip_cap_mode = "conwip"
        cfg.wip_cap_units = cap
    return cfg


def test_t31_conwip_off_by_default_and_huge_cap_matches_unlimited():
    """默认不开启；上限足够大时与无上限仿真逐位一致（不插入任何额外事件）。"""
    graph = _serial_line([360.0] * 5)
    base = run_discrete_simulation(graph, 100.0, AVAIL, _conwip_cfg(None, ct_cv=0.2))
    big = run_discrete_simulation(graph, 100.0, AVAIL, _conwip_cfg(100000.0, ct_cv=0.2))

    assert base.wip_cap_mode == "none" and base.wip_cap_units is None
    assert base.conwip_active_max_units is None and base.conwip_blocked_starts is None
    assert big.wip_cap_mode == "conwip" and big.wip_cap_units == 100000.0
    assert big.conwip_active_max_units is not None and big.conwip_blocked_starts == 0.0

    assert big.avg_daily_throughput == base.avg_daily_throughput
    assert big.avg_lead_time_days == base.avg_lead_time_days
    assert big.avg_wip_units == base.avg_wip_units
    assert big.service_level_pct == base.service_level_pct
    assert [p.completed_units for p in big.process_metrics] == [p.completed_units for p in base.process_metrics]


def test_t31_conwip_invariant_and_monotonic_th_ct():
    """通行卡不变量（active ≤ 上限）；W0 与 2×W0 呈吞吐、流动时间单调递增。"""
    graph = _serial_line([360.0] * 5)
    demand = 100.0  # 过量投料：不限上限时边界内在制品会持续堆积
    w0 = compute_flow_diagnostics(graph, demand, AVAIL).core.w0_units

    rows: list[tuple[float, float]] = []
    for cap in (w0, 2 * w0, 3 * w0):
        r = run_discrete_simulation(graph, demand, AVAIL, _conwip_cfg(cap, ct_cv=0.2))
        mfg = r.flow_boundaries["manufacturing"]
        assert r.conwip_active_max_units is not None
        assert r.conwip_active_max_units <= cap + 1e-6
        assert r.conwip_blocked_starts is not None and r.conwip_blocked_starts > 0
        rows.append((mfg.throughput_per_day, mfg.avg_ct_days or 0.0))

    for i in range(1, len(rows)):
        assert rows[i][0] >= rows[i - 1][0] - 1e-9
        assert rows[i][1] >= rows[i - 1][1] - 1e-9
    assert rows[1][0] > rows[0][0]
    assert rows[1][1] > rows[0][1]


def test_t31_initial_wip_over_cap_is_trimmed():
    """t=0 初始边界在制品超限时裁剪到上限，裁剪过程不计入峰值。"""
    graph = _serial_line([360.0] * 5, buffer_qty=40.0)
    r = run_discrete_simulation(graph, 80.0, AVAIL, _conwip_cfg(10.0, ct_cv=0.2))

    assert r.conwip_trimmed_units is not None and r.conwip_trimmed_units > 0
    assert r.conwip_active_max_units is not None and r.conwip_active_max_units <= 10.0 + 1e-6
    assert r.flow_boundaries["manufacturing"].wip_window_start <= 10.0 + 1e-6


# ---------- V1.3 T3.1 复审整改：配置校验、释放路径与多输入门控 ----------


def test_t31_conwip_requires_cap_units():
    """启用 CONWIP 必须给出正数上限：缺少上限时模型校验直接报错（禁止静默退化为关闭）。"""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SimulationConfigIn(wip_cap_mode="conwip")
    with pytest.raises(ValidationError):
        SimulationConfigIn(wip_cap_mode="conwip", wip_cap_units=0.0)
    with pytest.raises(ValidationError):
        SimulationConfigIn(wip_cap_mode="conwip", wip_cap_units=-5.0)
    assert SimulationConfigIn(wip_cap_mode="conwip", wip_cap_units=10.0).wip_cap_units == 10.0
    # 关闭态不要求上限；携带上限也不报错，由引擎按关闭处理
    assert SimulationConfigIn().wip_cap_mode == "none"
    assert SimulationConfigIn(wip_cap_mode="none", wip_cap_units=10.0).wip_cap_units == 10.0


def test_t31_engine_rejects_conwip_without_cap():
    """绕过模型校验的构造路径（model_construct）也必须在引擎层报错，不得静默关闭门控。"""
    graph = _serial_line([360.0, 360.0])
    bad = SimulationConfigIn.model_construct(wip_cap_mode="conwip", wip_cap_units=None)
    with pytest.raises(ValueError):
        run_discrete_simulation(graph, 80.0, AVAIL, bad)


def test_t31_conwip_without_cap_is_rejected_by_api(client: TestClient):
    """接口层：conwip 缺少上限时明确报错（422），不得静默按关闭处理。"""
    projects = client.get("/api/projects").json()
    alt_id = projects[0]["alternatives"][0]["id"]
    body = {"sim_days": 6, "warmup_days": 1, "replications": 2, "base_seed": 42, "wip_cap_mode": "conwip"}
    r = client.post(f"/api/alternatives/{alt_id}/simulate", json=body)
    assert r.status_code == 422, r.text
    assert "wip_cap_units" in r.text

    ok = client.post(f"/api/alternatives/{alt_id}/simulate", json={**body, "wip_cap_units": 50.0})
    assert ok.status_code == 201, ok.text


def _scrap_line() -> VsmGraph:
    """两工序串联线，首工序 50% 报废（报废件直接离开制造边界）。"""
    graph = _serial_line([360.0, 360.0])
    p1 = next(n for n in graph.nodes if n.id == "p1")
    p1.data["scrapRatePct"] = 50.0
    return graph


def test_t31_scrap_release_wakes_blocked_entries():
    """报废释放通行卡：上限=1 且首工序高报废率时，被拦下的入口必须能被唤醒继续投料。"""
    graph = _scrap_line()
    tight = run_discrete_simulation(graph, 80.0, AVAIL, _conwip_cfg(1.0, ct_cv=0.2))
    loose = run_discrete_simulation(graph, 80.0, AVAIL, _conwip_cfg(100000.0, ct_cv=0.2))
    mfg = tight.flow_boundaries["manufacturing"]

    assert tight.conwip_blocked_starts is not None and tight.conwip_blocked_starts > 0
    assert tight.conwip_active_max_units is not None and tight.conwip_active_max_units <= 1.0 + 1e-6
    assert mfg.scrap_out_count > 0 and mfg.exits_count > 0
    # 被拦下的入口在报废释放后继续投料：进入量与无上限场景同量级（未停摆）
    assert mfg.entries_count >= 0.3 * loose.flow_boundaries["manufacturing"].entries_count
    assert tight.daily_series[-1].output_units > 0


def _combined_release_graph(with_bypass: bool = True) -> VsmGraph:
    """组合案例：报废 + 装配合流消耗 + 边界外转移三条释放路径同时存在。

    sup1 → p1（30% 报废）→ b1 ┐
    sup2 → p2 → b2（BOM 2）  ┴→ pA（装配）→ b3 → pB（瓶颈）→ 客户
                                    └→ b_fg（成品缓冲，位于制造边界之外）

    说明：p1 节拍放大到 480s，让两条支路产出与装配消耗大致匹配（避免单支路独占通行卡）；
    b_fg 初始 400 件保证统计期内持续被客户取件，从而不断触发 b3 → b_fg 的边界外转移。
    """
    nodes = [
        _supplier("sup1", y=0.0),
        _supplier("sup2", y=300.0),
        _process("p1", 480.0, y=0.0),
        _process("p2", 360.0, y=300.0),
        _buffer("b1", 0.0, y=0.0),
        _buffer("b2", 0.0, y=300.0),
        _process("pA", 360.0, y=150.0, ntype="assembly_process"),
        _buffer("b3", 0.0, y=150.0),
        _process("pB", 900.0, y=150.0),
        _buffer("b_fg", 400.0, y=450.0),
        _customer("cust"),
    ]
    edges = [
        _edge("e-sup1-p1", "sup1", "p1"),
        _edge("e-sup2-p2", "sup2", "p2"),
        _edge("e-p1-b1", "p1", "b1"),
        _edge("e-p2-b2", "p2", "b2"),
        _edge("e-b1-pA", "b1", "pA", bom=1.0),
        _edge("e-b2-pA", "b2", "pA", bom=2.0),
        _edge("e-pA-b3", "pA", "b3"),
        _edge("e-b3-pB", "b3", "pB"),
        _edge("e-pB-cust", "pB", "cust"),
    ]
    if with_bypass:
        edges.append(_edge("e-b3-bfg", "b3", "b_fg"))
    graph = VsmGraph.model_validate({"nodes": nodes, "edges": edges})
    p1 = next(n for n in graph.nodes if n.id == "p1")
    p1.data["scrapRatePct"] = 30.0
    return graph


def test_t31_combined_release_paths_keep_blocked_entries_flowing():
    """组合案例：三条释放路径同时存在时，被拦入口持续被唤醒并保持产出。"""
    graph = _combined_release_graph(with_bypass=True)
    plain_graph = _combined_release_graph(with_bypass=False)
    tight = run_discrete_simulation(graph, 40.0, AVAIL, _conwip_cfg(12.0, ct_cv=0.2))
    loose = run_discrete_simulation(graph, 40.0, AVAIL, _conwip_cfg(100000.0, ct_cv=0.2))
    plain_tight = run_discrete_simulation(plain_graph, 40.0, AVAIL, _conwip_cfg(12.0, ct_cv=0.2))
    plain_loose = run_discrete_simulation(plain_graph, 40.0, AVAIL, _conwip_cfg(100000.0, ct_cv=0.2))
    mfg = tight.flow_boundaries["manufacturing"]

    def _completed(res, node_id: str) -> float:
        return next(pm for pm in res.process_metrics if pm.node_id == node_id).completed_units

    # 门控确实生效
    assert tight.conwip_blocked_starts is not None and tight.conwip_blocked_starts > 0
    assert tight.conwip_active_max_units is not None and tight.conwip_active_max_units <= 12.0 + 1e-6
    # 报废出界与装配消耗两条释放路径被实际触发
    assert mfg.scrap_out_count > 0
    assert _completed(tight, "pA") > 0
    # 边界外转移释放路径被触发：工件经 b3 → b_fg 离开制造边界，末工序完工量低于无旁路对照
    assert _completed(loose, "pB") < _completed(plain_loose, "pB")
    # 释放后被拦入口继续投料（未停摆）：有旁路释放时入口投料明显高于无旁路
    assert mfg.entries_count > plain_tight.flow_boundaries["manufacturing"].entries_count
    assert sum(1 for d in tight.daily_series if d.output_units > 0) >= len(tight.daily_series) // 2


def _mixed_source_graph(with_empty_raw: bool) -> VsmGraph:
    """p2 同时连接边界内缓冲 b_int 与（可选）空的原料入口缓冲 b_raw。"""
    nodes: list[dict] = [
        _supplier("sup"),
        _process("p1", 360.0, y=0.0),
        _buffer("b_int", 0.0, y=0.0),
        _process("p2", 360.0, y=0.0),
        _customer("cust"),
    ]
    edges: list[dict] = [
        _edge("e-sup-p1", "sup", "p1"),
        _edge("e-p1-bint", "p1", "b_int"),
        _edge("e-bint-p2", "b_int", "p2"),
        _edge("e-p2-cust", "p2", "cust"),
    ]
    if with_empty_raw:
        nodes.append(_buffer("b_raw", 0.0, y=300.0))
        edges.append(_edge("e-braw-p2", "b_raw", "p2"))
    return VsmGraph.model_validate({"nodes": nodes, "edges": edges})


def test_t31_multi_input_gate_uses_actual_source():
    """多输入工序只按本次实际取料来源判断：接上空的原料入口缓冲不得让工序被误拦。"""
    base = run_discrete_simulation(_mixed_source_graph(False), 80.0, AVAIL, _conwip_cfg(2.0, ct_cv=0.2))
    mixed = run_discrete_simulation(_mixed_source_graph(True), 80.0, AVAIL, _conwip_cfg(2.0, ct_cv=0.2))

    assert base.conwip_blocked_starts is not None and base.conwip_blocked_starts > 0
    # p2 实际从边界内缓冲取料：拦截次数与吞吐必须与「不接入口缓冲」的基线一致
    assert mixed.conwip_blocked_starts == base.conwip_blocked_starts
    assert mixed.avg_daily_throughput == base.avg_daily_throughput
    assert mixed.avg_lead_time_days == base.avg_lead_time_days
    assert mixed.avg_wip_units == base.avg_wip_units


# ---------- V1.3 T3.2：异步 WIP 扫描实验引擎与 API ----------


def test_t32_default_points_are_deduped_and_floored():
    """默认扫描点按 W_0 的倍数四舍五入、去重递增，保底最小 1。"""
    assert default_wip_sweep_points(10.0) == [5, 8, 10, 13, 15, 20, 25, 30, 40]
    assert default_wip_sweep_points(1.0) == [1, 2, 3, 4]
    assert default_wip_sweep_points(0.0) == [1]
    pts = default_wip_sweep_points(7.3)
    assert pts == sorted(set(pts))
    assert pts[0] >= 1


def test_t32_sweep_recommendation_picks_smallest_qualifying_cap():
    """可达标时推荐区间取满足目标的最小上限；所有更低的非停滞点都不达标。"""
    graph = _serial_line([360.0] * 5)
    seen: list[tuple[int, int]] = []
    res = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=60.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(sim_days=10.0, warmup_days=2.0, replications=3),
        target_service_level_pct=95.0,
        wip_points=[1, 3, 10, 60],
        progress_cb=lambda done, total: seen.append((done, total)),
    )

    assert [p.wip_cap for p in res.points] == [1, 3, 10, 60]
    assert res.w0_units > 0 and res.rb_per_day > 0
    for point in res.points:
        assert point.th_ci95 >= 0.0 and point.ct_ci95_days >= 0.0
        assert point.conwip_active_max_units is not None
        assert point.conwip_active_max_units <= point.wip_cap + 1e-6
        assert not point.stalled

    rec = res.recommendation
    assert rec.target_achievable is True
    assert rec.wip_cap_low is not None and rec.wip_cap_high is not None
    assert rec.wip_cap_low <= rec.wip_cap_high
    # 整改 A4（P0-03）：上界必须是已实际仿真且连续达标的扫描点，不再使用未测的裕度值。
    # 裕度上限 = max(下限 + 1, ceil(10 × 1.2)) = 12；已测点中 ≥ 10 且 ≤ 12 的只有 10
    # （下一档 60 超出裕度），因此上界取 10，而不是未仿真过的 12。
    assert rec.wip_cap_low == 10
    assert rec.wip_cap_high == 10
    low_point = next(p for p in res.points if p.wip_cap == rec.wip_cap_low)
    assert low_point.service_level_pct >= 95.0 - 1e-9
    for point in res.points:
        if point.wip_cap < rec.wip_cap_low:
            assert point.service_level_pct < 95.0 - 1e-9

    # 进度按「扫描点数 × 复制数」推进，且单调不减
    assert seen and seen[-1] == (12, 12)
    assert all(seen[i][0] <= seen[i + 1][0] for i in range(len(seen) - 1))


def test_t32_sweep_marks_stalled_points_and_excludes_them():
    """停滞点（统计期内制造边界无进入与产出）显式标记，且不计入推荐区间。"""
    graph = _combined_release_graph(with_bypass=False)
    res = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=40.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(sim_days=12.0, warmup_days=1.0, replications=2),
        wip_points=[1, 12],
    )

    stalled = [p for p in res.points if p.stalled]
    assert stalled and stalled[0].wip_cap == 1
    assert stalled[0].th_mean == 0.0
    assert res.recommendation.wip_cap_low != 1
    assert any("停滞" in note for note in res.notes)


def test_t32_sweep_reports_unachievable_when_demand_exceeds_rb():
    """需求超过瓶颈有效产能上限时明确返回不可达标与原因，不给出任何推荐数字。"""
    graph = _serial_line([360.0] * 5)
    res = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=500.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(sim_days=8.0, warmup_days=1.0, replications=2),
        wip_points=[5, 50],
    )

    rec = res.recommendation
    assert rec.target_achievable is False
    assert rec.wip_cap_low is None and rec.wip_cap_high is None
    assert rec.reason is not None and "r_b" in rec.reason


def test_t32_sweep_rejects_conwip_base_config_and_bad_points():
    """扫描点由引擎统一设置上限：基础配置自带 conwip 或扫描点非法时直接报错。"""
    graph = _serial_line([360.0, 360.0])
    with pytest.raises(ValueError):
        run_wip_sweep_experiment(
            graph=graph,
            customer_demand_per_day=80.0,
            available_time_sec_per_day=AVAIL,
            config=_conwip_cfg(10.0),
            wip_points=[5],
        )
    with pytest.raises(ValueError):
        run_wip_sweep_experiment(
            graph=graph,
            customer_demand_per_day=80.0,
            available_time_sec_per_day=AVAIL,
            config=_cfg(),
            wip_points=[0, -3],
        )


def test_t32_engine_strictly_rejects_illegal_points():
    """引擎层与 API 层同一套边界：非法扫描点直接报错，不截断、不强制转换。"""
    graph = _serial_line([360.0, 360.0])
    kwargs = {
        "graph": graph,
        "customer_demand_per_day": 80.0,
        "available_time_sec_per_day": AVAIL,
        "config": _cfg(sim_days=3.0, warmup_days=1.0, replications=1),
    }
    # 越界：此前会被静默截断为 1_000_000
    with pytest.raises(ValueError):
        run_wip_sweep_experiment(**kwargs, wip_points=[1_000_001])
    # 超过 30 个扫描点：此前全部接受
    with pytest.raises(ValueError):
        run_wip_sweep_experiment(**kwargs, wip_points=list(range(1, 32)))
    # 非整数：此前会被 int() 强制转换为 1
    with pytest.raises(ValueError):
        run_wip_sweep_experiment(**kwargs, wip_points=[1.9])
    # 空数组：此前会静默回退到默认扫描点
    with pytest.raises(ValueError):
        run_wip_sweep_experiment(**kwargs, wip_points=[])

    # 合法重复点仍按「先校验、后去重排序」处理
    res = run_wip_sweep_experiment(**kwargs, wip_points=[2, 1, 2])
    assert [p.wip_cap for p in res.points] == [1, 2]


def test_t32_sweep_can_be_cancelled():
    """取消检查生效时抛出 SimulationCancelledError，后台作业据此标记为已取消。"""
    graph = _serial_line([360.0] * 5)
    calls: list[int] = []

    def _cancel() -> bool:
        calls.append(1)
        return len(calls) >= 2

    with pytest.raises(SimulationCancelledError):
        run_wip_sweep_experiment(
            graph=graph,
            customer_demand_per_day=60.0,
            available_time_sec_per_day=AVAIL,
            config=_cfg(sim_days=8.0, warmup_days=1.0, replications=5),
            wip_points=[5, 20],
            cancel_check=_cancel,
        )


def test_t32_wip_sweep_job_api(client: TestClient):
    """异步作业全链路：启动 → 轮询 → 完成；并校验配置与作业 ID 的错误分支。"""
    projects = client.get("/api/projects").json()
    alt_id = projects[0]["alternatives"][0]["id"]
    body: dict[str, Any] = {
        "target_service_level_pct": 90.0,
        "wip_points": [2, 8],
        "sim_config": {"sim_days": 6, "warmup_days": 1, "replications": 2, "base_seed": 42},
    }
    started = client.post(f"/api/alternatives/{alt_id}/wip-sweep/jobs", json=body)
    assert started.status_code == 202, started.text
    job_id = started.json()["job_id"]

    cur: dict[str, Any] = {}
    for _ in range(300):
        cur = client.get(f"/api/wip-sweep-jobs/{job_id}").json()
        if cur["status"] in {"completed", "failed", "cancelled"}:
            break
        time.sleep(0.1)
    assert cur["status"] == "completed", cur
    assert cur["progress_pct"] == 100.0
    assert cur["total_runs"] == 4 and cur["completed_runs"] == 4
    result = cur["result"]
    assert [p["wip_cap"] for p in result["points"]] == [2, 8]
    assert result["recommendation"]["target_service_level_pct"] == 90.0
    assert result["w0_units"] > 0 and result["rb_per_day"] > 0

    # 基础配置自带 conwip → 400；conwip 缺少上限 → 422（模型校验）
    conwip_body = {
        **body,
        "sim_config": {**body["sim_config"], "wip_cap_mode": "conwip", "wip_cap_units": 5},
    }
    assert client.post(f"/api/alternatives/{alt_id}/wip-sweep/jobs", json=conwip_body).status_code == 400
    no_cap = {**body, "sim_config": {**body["sim_config"], "wip_cap_mode": "conwip"}}
    rejected = client.post(f"/api/alternatives/{alt_id}/wip-sweep/jobs", json=no_cap)
    assert rejected.status_code == 422 and "wip_cap_units" in rejected.text
    # 空扫描点数组 → 422
    assert client.post(f"/api/alternatives/{alt_id}/wip-sweep/jobs", json={**body, "wip_points": []}).status_code == 422
    # 未知作业 → 404
    assert client.get("/api/wip-sweep-jobs/does-not-exist").status_code == 404
    assert client.post("/api/wip-sweep-jobs/does-not-exist/cancel").status_code == 404


def test_t32_apply_candidate_clones_with_boundary_suggestion(client: TestClient):
    """一键建方案：克隆方案并把推荐上限写入描述与制造边界内看板/缓冲的建议属性，源方案不变。"""
    projects = client.get("/api/projects").json()
    alt_id = projects[0]["alternatives"][0]["id"]
    src = client.get(f"/api/alternatives/{alt_id}").json()
    boundary_buffers = set(manufacturing_boundary_buffer_ids(VsmGraph.model_validate(src["graph"])))
    assert boundary_buffers

    created = client.post(
        f"/api/alternatives/{alt_id}/wip-sweep/apply-candidate",
        json={"name": "未来状态 WIP12", "recommended_wip_cap": 12},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["id"] != alt_id
    assert body["is_main"] is False
    assert "12" in body["description"]

    for node in body["graph"]["nodes"]:
        data = node.get("data") or {}
        if node["id"] in boundary_buffers:
            assert data.get("wipCapSuggestion", {}).get("wipCapUnits") == 12
        else:
            assert "wipCapSuggestion" not in data

    src_after = client.get(f"/api/alternatives/{alt_id}").json()
    for node in src_after["graph"]["nodes"]:
        assert "wipCapSuggestion" not in (node.get("data") or {})

    # 用户给出改善说明时以用户文案为准
    custom = client.post(
        f"/api/alternatives/{alt_id}/wip-sweep/apply-candidate",
        json={"name": "未来状态 WIP8", "recommended_wip_cap": 8, "description": "自定义改善说明"},
    )
    assert custom.status_code == 201, custom.text
    assert custom.json()["description"] == "自定义改善说明"


# ---------- V1.3 T3.4 复审 N1：扫描入参共享纯校验 ----------


def test_t34_shared_wip_sweep_validation(client: TestClient):
    """REST / MCP / 引擎共用同一套纯校验：扫描点与仿真配置前置校验只在 backend.schemas 定义一次。"""
    # 1) 共享函数本身：None 放行、合法重复点去重排序、非法输入一律 ValueError
    assert normalize_wip_sweep_points(None) is None
    assert normalize_wip_sweep_points([3, 1, 3]) == [1, 3]
    for bad in ([], list(range(1, 32)), [0], [1_000_001], [1.9], [True]):
        with pytest.raises(ValueError):
            normalize_wip_sweep_points(bad)

    # 2) Schema 走同一函数：非法点被拒，合法重复点同样去重排序
    with pytest.raises(ValidationError):
        WipSweepRequest(wip_points=[0])
    assert WipSweepRequest(wip_points=[3, 1, 3]).wip_points == [1, 3]

    # 3) 引擎与共享函数报同一条消息（不存在两套边界）
    kwargs = {
        "graph": _serial_line([360.0, 360.0]),
        "customer_demand_per_day": 80.0,
        "available_time_sec_per_day": AVAIL,
        "config": _cfg(sim_days=3.0, warmup_days=1.0, replications=1),
    }
    with pytest.raises(ValueError) as shared_exc:
        normalize_wip_sweep_points([1_000_001])
    with pytest.raises(ValueError) as engine_exc:
        run_wip_sweep_experiment(**kwargs, wip_points=[1_000_001])
    assert str(engine_exc.value) == str(shared_exc.value)

    # 4) 配置前置校验共用：引擎与 REST 报同一条消息
    with pytest.raises(ValueError) as cfg_exc:
        validate_wip_sweep_sim_config(_conwip_cfg(10.0))
    with pytest.raises(ValueError):
        run_wip_sweep_experiment(**{**kwargs, "config": _conwip_cfg(10.0)}, wip_points=[5])

    projects = client.get("/api/projects").json()
    alt_id = projects[0]["alternatives"][0]["id"]
    body: dict[str, Any] = {
        "wip_points": [2],
        "sim_config": {"sim_days": 6, "warmup_days": 1, "replications": 1},
    }
    rejected = client.post(
        f"/api/alternatives/{alt_id}/wip-sweep/jobs",
        json={
            **body,
            "sim_config": {**body["sim_config"], "wip_cap_mode": "conwip", "wip_cap_units": 5},
        },
    )
    assert rejected.status_code == 400
    assert str(cfg_exc.value) in rejected.json()["detail"]


# ---------- V1.2 复审 P2-3：按批到货的到达波动 ----------


def test_p23_batch_arrival_variability_reported_separately():
    """按批到货时按件 CV_a 被批内零间隔放大；另给出按批次到达波动与平均批大小供对照。"""
    sup = _supplier("sup", batch=8.0)
    sup["data"]["deliveryFrequencyDays"] = 0.5
    nodes = [
        sup,
        _buffer("b_raw", 0.0),
        _process("p1", 600.0),
        _buffer("b_fg", 0.0),
        _customer("cust", 16.0),
    ]
    edges = [
        _edge("e-sup-braw", "sup", "b_raw"),
        _edge("e-braw-p1", "b_raw", "p1"),
        _edge("e-p1-bfg", "p1", "b_fg"),
        _edge("e-bfg-cust", "b_fg", "cust"),
    ]
    graph = VsmGraph.model_validate({"nodes": nodes, "edges": edges})
    sim = run_discrete_simulation(graph, 16.0, AVAIL, _cfg(sim_days=20.0, warmup_days=2.0, replications=1))

    row = next(r for r in sim.process_metrics if r.node_id == "p1")
    # 每 0.5 天到货 8 件、间隔恒定：批间间隔无波动 → 按批次 CV_a 为 0；
    # 按件间隔每批含 7 个零间隔，波动被明显放大
    assert row.sim_cv_a_batch == 0.0
    assert row.sim_cv_a is not None and row.sim_cv_a > 1.0
    assert row.sim_batch_size_mean == pytest.approx(8.0, abs=0.01)

    # 诊断层透传：排队估算仍按按件口径（cv_a_source=simulation），按批次值只作对照
    d = compute_flow_diagnostics(graph, 16.0, AVAIL, simulation=sim)
    var = next(v for v in d.process_variability if v.node_id == "p1")
    assert var.cv_a_source == "simulation"
    assert var.sim_cv_a == pytest.approx(row.sim_cv_a, abs=1e-6)
    assert var.sim_cv_a_batch == 0.0
    assert var.sim_batch_size_mean == pytest.approx(8.0, abs=0.01)


# ---------- V1.2 复审 P2-4：极高 WIP 下的曲线横轴可读性 ----------


def test_p24_curves_log_spaced_keep_knee_readable():
    """曲线按对数等比采样：当前在制品远高于 W0 时，拐点附近仍有足够采样点（对数横轴可读）。"""
    rb_per_day, t0_days = 80.0, 0.0625  # W0 = 5 件
    curves = build_benchmark_curves(rb_per_day, t0_days, 500.0)  # w_max = max(20, 700, 10) = 700
    wips = [p.wip for p in curves]

    assert wips == sorted(set(wips))
    assert wips[0] == pytest.approx(1.0)
    assert wips[-1] == pytest.approx(700.0)
    assert 40 <= len(curves) <= 60
    # 强制插点：W0 与当前在制品；W0 处 Best 曲线正好折点
    assert 5.0 in wips and 500.0 in wips
    at_w0 = next(p for p in curves if p.wip == 5.0)
    assert at_w0.th_best == pytest.approx(rb_per_day)
    assert at_w0.ct_best_days == pytest.approx(t0_days)
    # 拐点附近（≤ 2·W0）采样点足够：线性等距采样时该区间只有 1 个点
    assert sum(1 for w in wips if w <= 10.0) >= 8
    # 除两处强制插点外，相邻采样比值等于公比（对数等比）
    ratio = 700.0 ** (1 / 47)
    ratios = [wips[i + 1] / wips[i] for i in range(len(wips) - 1)]
    assert sum(1 for r in ratios if abs(r - ratio) < 1e-3) >= 40
