"""工厂物理学（Factory Physics）V1.1 黄金案例测试（G1–G6）。

覆盖 docs/factory-physics-dev-plan.md 第 5 节 T1.3 的六个黄金案例，以及
当前 WIP 基准点公式、静态口径、自定义区间回退 / 显式子区间与 REST 接口。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.factory_physics import FLOW_BASIS_CURRENT, compute_flow_diagnostics, evaluate_at_wip
from backend.kpi_engine import calculate_vsm_kpis
from backend.routes import _load_stored_sim_result
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph
from backend.seed import build_multiproduct_branch_graph
from backend.sim_engine import run_discrete_simulation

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

    # 受限口径下只有 force_curves 才给当前 WIP 的基准点
    forced = compute_flow_diagnostics(_g5_graph(), 200.0, AVAIL, force_curves=True)
    assert forced.benchmark_at_current_wip is not None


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
    assert body["curves"] == []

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
