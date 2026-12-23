"""工厂物理学 V1.1.1 黄金案例测试（G7–G16）、输入版本隔离与 REST / MCP 一致性。

覆盖 docs/factory-physics-dev-plan.md 的 V1.1.1 章节：
- G7 边界身份（子区间不得复用全线统计）、G16 不同测量区间的身份与终点缓冲口径；
- G8 短节拍数值精度、G11 半开统计窗口（无两端重复计数）；
- G9 装配合流单位不可比、G13 报废纳入守恒与利特尔检验、G14 交付边界欠交补交；
- G10 静态估算的物理一致性、G15 无法观测流动时间时不做独立自检；
- G12 输入版本隔离（快照 / 指纹匹配 / 未核验）、旧口径历史结果不得当作新口径复用；
- REST 与 MCP 共用同一服务后的结果一致性。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

# 复用 G1–G6 的图谱构造与确定性仿真配置（tests 目录无 __init__.py，pytest prepend 模式可直接导入）
from test_factory_physics_golden import (
    AVAIL,
    _buffer,
    _cfg,
    _customer,
    _edge,
    _g5_graph,
    _process,
    _serial_line,
    _supplier,
)

from backend.app import create_app
from backend.db import get_session_factory
from backend.factory_physics import FLOW_BASIS_CURRENT, compute_flow_diagnostics
from backend.models import SimulationRun
from backend.schemas import VsmGraph
from backend.sim_engine import run_discrete_simulation

# ---------- 图谱构造 ----------


def _set_measurement(graph: VsmGraph, mapping: dict[str, str | None]) -> None:
    """设置 / 清除节点上的度量起点（start）与终点（end）标记。"""
    for node in graph.nodes:
        if node.id not in mapping:
            continue
        value = mapping[node.id]
        if value is None:
            node.data.pop("measurementPoint", None)
        else:
            node.data["measurementPoint"] = value


def _scrap_line() -> VsmGraph:
    """两道工序直连，第二道良率 50%：稳定运行但持续报废。"""
    nodes = [
        _supplier("sup", batch=100000.0),
        _process("p1", 180),
        _process("p2", 180),
        _customer("cust"),
    ]
    for node in nodes:
        if node["id"] == "p2":
            node["data"]["yieldPct"] = 50
    edges = [
        _edge("e1", "sup", "p1"),
        _edge("e2", "p1", "p2"),
        _edge("e3", "p2", "cust"),
    ]
    return VsmGraph.model_validate({"nodes": nodes, "edges": edges})


def _preloaded_line() -> VsmGraph:
    """供应商不再供货，中间缓冲预装 300 件：统计期内只有预装件出界。"""
    nodes = [
        _supplier("sup", batch=0.0),
        _process("p1", 360),
        _buffer("b1", 300),
        _process("p2", 360),
        _customer("cust"),
    ]
    edges = [
        _edge("e1", "sup", "p1"),
        _edge("e2", "p1", "b1"),
        _edge("e3", "b1", "p2"),
        _edge("e4", "p2", "cust"),
    ]
    return VsmGraph.model_validate({"nodes": nodes, "edges": edges})


def _delivery_line(fg_qty: float, batch: float, freq_days: float, ct: float) -> VsmGraph:
    """供应商 → 工序 → 成品缓冲（预装 fg_qty）→ 客户；需求高于产能以触发欠交与补交。"""
    supplier = _supplier("sup", batch=batch)
    supplier["data"]["deliveryFrequencyDays"] = freq_days
    nodes = [supplier, _process("p1", ct), _buffer("b-fg", fg_qty), _customer("cust")]
    edges = [
        _edge("e1", "sup", "p1"),
        _edge("e2", "p1", "b-fg"),
        _edge("e3", "b-fg", "cust"),
    ]
    return VsmGraph.model_validate({"nodes": nodes, "edges": edges})


# ---------- G7：五工序全线仿真后改查 P2–P3 子段 ----------


def test_g7_subrange_does_not_reuse_full_line_stats():
    graph = _serial_line([360] * 5)
    _set_measurement(graph, {"p1": "start", "p5": "end"})
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=10.0, warmup_days=2.0, replications=2))
    assert sim.flow_metrics_basis == FLOW_BASIS_CURRENT

    sub = compute_flow_diagnostics(
        graph, 80.0, AVAIL, simulation=sim, boundary="custom_range", subrange_start_id="p2", subrange_end_id="p3"
    )
    # 不得复用全线动态 WIP / CT：回退静态并写明仿真时的区间
    assert sub.data_source_mode == "static_estimate"
    assert sub.boundary == "custom_range"
    assert sub.boundary_fallback_reason is not None
    assert "仿真时的区间" in sub.boundary_fallback_reason
    assert "p1" in sub.boundary_fallback_reason and "p5" in sub.boundary_fallback_reason
    assert sub.littles_law.status == "skipped_static"
    assert sub.flow_balance.status == "skipped_static"
    # 静态基准按子段自身计算：T0 = 12 min、W0 = 2、在机 2 件
    assert sub.core.t0_eff_days == pytest.approx(2 * 360 / AVAIL)
    assert sub.core.w0_units == pytest.approx(2.0)
    assert sub.core.wip_units == pytest.approx(2.0)
    assert sub.core.ct_days == pytest.approx(2 * 360 / AVAIL)

    # 把度量起终点改为 P2–P3 重跑后，动态值 ≈ 2 件 / 12 min
    _set_measurement(graph, {"p1": None, "p5": None, "p2": "start", "p3": "end"})
    sim2 = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=10.0, warmup_days=2.0, replications=2))
    stats = sim2.flow_boundaries["custom_range"]
    assert stats.start_node_id == "p2"
    assert stats.end_node_id == "p3"
    assert stats.included_node_ids == ["b2", "p2", "p3"]

    dyn = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim2, boundary="custom_range")
    assert dyn.data_source_mode == "simulation"
    assert dyn.boundary_fallback_reason is None
    assert dyn.core.wip_units == pytest.approx(2.0, abs=0.05)
    assert dyn.core.ct_days == pytest.approx(2 * 360 / AVAIL, rel=0.02)
    assert dyn.flow_balance.status == "balanced"
    assert dyn.littles_law.status == "consistent"


# ---------- G8：单工序 1 / 5 / 10 / 30 / 60 秒节拍 ----------


@pytest.mark.parametrize("ct", [1.0, 5.0, 10.0, 30.0, 60.0])
def test_g8_short_cycle_time_keeps_precision(ct: float):
    capacity = AVAIL / ct
    graph = _serial_line([ct])
    for node in graph.nodes:
        if node.type == "supplier":
            node.data["batchSize"] = capacity * 4
    sim = run_discrete_simulation(graph, capacity, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0, replications=1))
    d = compute_flow_diagnostics(graph, capacity, AVAIL, simulation=sim)

    assert d.data_source_mode == "simulation"
    # 流动时间不得被提前舍入为 0
    assert d.core.ct_days is not None and d.core.ct_days > 0
    assert d.core.ct_days == pytest.approx(ct / AVAIL, rel=0.01)
    assert d.core.wip_units == pytest.approx(1.0, abs=0.02)
    assert d.core.th_per_day == pytest.approx(capacity, rel=0.01)
    assert d.littles_law.status == "consistent"
    assert d.littles_law.relative_error_pct is not None
    assert d.littles_law.relative_error_pct < 1.0
    assert d.flow_balance.status == "balanced"
    assert d.flow_balance.residual_units == pytest.approx(0.0, abs=1e-6)


# ---------- G9：2+1 BOM 稳定装配（单位不可比） ----------


def test_g9_assembly_units_incompatible_skips_conservation_and_littles():
    graph = _g5_graph()
    sim = run_discrete_simulation(graph, 200.0, AVAIL, _cfg(sim_days=10.0, warmup_days=2.0, replications=2))
    d = compute_flow_diagnostics(graph, 200.0, AVAIL, simulation=sim)

    assert d.data_source_mode == "simulation"
    assert d.flow_balance.status == "skipped_incompatible_units"
    assert d.littles_law.status == "skipped_incompatible_units"
    assert "装配合流" in d.flow_balance.explanation
    assert d.littles_law.relative_error_pct is None
    # 不误判非稳态
    assert "non_steady_diverging" not in {f.code for f in d.findings}
    # 静态瓶颈与关键路径分析保留
    assert d.core.rb_per_day == pytest.approx(240.0)
    assert d.core.t0_basis == "critical_path"
    assert d.applicability.level == "restricted"
    assert d.unit_basis_note == "按 BOM 折算成品等价件"


# ---------- G10：无排队静态串联线 ----------


def test_g10_static_estimate_is_physically_consistent():
    graph = _serial_line([360] * 5)
    d = compute_flow_diagnostics(graph, 80.0, AVAIL)

    assert d.data_source_mode == "static_estimate"
    assert d.core.wip_in_process_units == pytest.approx(5.0)
    assert d.core.wip_units == pytest.approx(5.0)
    assert d.core.in_process_basis == "static_estimate"
    assert d.core.ct_days == pytest.approx(5 * 360 / AVAIL)
    assert d.core.ct_days >= d.core.t0_eff_days
    assert d.core.ct_p95_days is None
    assert d.core.static_estimate_note
    assert d.littles_law.status == "skipped_static"
    assert d.flow_balance.status == "skipped_static"
    assert d.benchmark_at_current_wip is not None
    assert d.benchmark_at_current_wip.position_level == "near"
    assert "不作运行优劣判断" in d.benchmark_at_current_wip.position_label


# ---------- G11：统计窗口 1 / 2 / 4 天（半开区间，无两端重复计数） ----------


@pytest.mark.parametrize(("sim_days", "expected"), [(2.0, 80.0), (3.0, 160.0), (5.0, 320.0)])
def test_g11_half_open_window_has_no_double_counting(sim_days: float, expected: float):
    graph = _serial_line([360] * 5)
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=sim_days, warmup_days=1.0, replications=1))
    mfg = sim.flow_boundaries["manufacturing"]

    assert mfg.window_days == pytest.approx(sim_days - 1.0)
    assert mfg.entries_count == pytest.approx(expected)
    assert mfg.exits_count == pytest.approx(expected)
    assert mfg.wip_window_start == pytest.approx(5.0)
    assert mfg.wip_window_end == pytest.approx(5.0)

    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim)
    assert d.flow_balance.status == "balanced"
    assert d.flow_balance.residual_units == pytest.approx(0.0, abs=1e-6)
    assert d.littles_law.status == "consistent"


# ---------- G13：高报废但稳定运行 ----------


def test_g13_scrap_counts_in_conservation_and_littles():
    graph = _scrap_line()
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=6.0, warmup_days=2.0, replications=2))
    mfg = sim.flow_boundaries["manufacturing"]
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim)

    assert mfg.scrap_out_count > 0
    assert d.flow_balance.status == "balanced"
    assert d.flow_balance.residual_units == pytest.approx(0.0, abs=1e-6)
    assert d.flow_balance.scrap_out_count == pytest.approx(mfg.scrap_out_count)
    # 分别保留合格品吞吐、报废流出量、全部离界速率及其对应 CT
    assert d.flow_balance.good_throughput_per_day == pytest.approx(mfg.throughput_per_day)
    assert d.flow_balance.scrap_out_per_day == pytest.approx(mfg.scrap_out_per_day)
    assert d.flow_balance.outflow_per_day == pytest.approx(mfg.throughput_per_day + mfg.scrap_out_per_day)
    assert d.flow_balance.avg_ct_good_days == pytest.approx(mfg.avg_ct_good_days)
    assert d.flow_balance.avg_ct_all_days == pytest.approx(mfg.avg_ct_days)
    # 主界面生产吞吐量仍采用合格品口径
    assert d.core.th_per_day == pytest.approx(mfg.throughput_per_day)
    # 利特尔检验按全部离界件（合格 + 报废）
    assert d.littles_law.status == "consistent"
    assert d.littles_law.outflow_per_day == pytest.approx(mfg.outflow_per_day)
    assert d.littles_law.scrap_out_count == pytest.approx(mfg.scrap_out_count)
    assert d.littles_law.relative_error_pct is not None
    assert d.littles_law.relative_error_pct < 1.0


# ---------- G14：交付边界发生欠交与补交 ----------


def test_g14_delivery_boundary_counts_each_shipment_once():
    graph = _delivery_line(fg_qty=150.0, batch=200.0, freq_days=1.0, ct=300.0)
    cfg = _cfg(sim_days=6.05, warmup_days=1.0, replications=1)
    cfg.enable_backorder = True
    sim = run_discrete_simulation(graph, 120.0, AVAIL, cfg)
    dlv = sim.flow_boundaries["delivery"]
    d = compute_flow_diagnostics(graph, 120.0, AVAIL, simulation=sim, boundary="delivery")

    assert d.data_source_mode == "simulation"
    # 欠交补交与即时发货两条路径都发生过
    assert sim.backorder_fulfilled_units is not None and sim.backorder_fulfilled_units > 0
    assert dlv.exits_count - sim.backorder_fulfilled_units > 0
    # 离界件数与客户实发量一致（每次发货只统计一次）
    assert dlv.exits_count == pytest.approx(sim.customer_daily_shipments * dlv.window_days, abs=1.0)
    assert d.flow_balance.status == "balanced"
    assert d.flow_balance.residual_units == pytest.approx(0.0, abs=1e-6)
    assert d.flow_balance.exits_good_count == pytest.approx(dlv.exits_count)
    assert d.littles_law.status != "inconsistent"


# ---------- G15：无出界件或只有预装件出界 ----------


def test_g15_unobservable_cycle_time_skips_self_check():
    # (a) 统计期内没有离界件
    graph_a = _serial_line([432000.0])
    sim_a = run_discrete_simulation(graph_a, 5.0, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0, replications=1))
    d_a = compute_flow_diagnostics(graph_a, 5.0, AVAIL, simulation=sim_a)

    assert sim_a.flow_boundaries["manufacturing"].lead_time_basis == "no_output"
    assert d_a.core.ct_days is None
    assert d_a.core.ct_p95_days is None
    assert d_a.littles_law.status == "skipped_inferred_ct"
    assert d_a.littles_law.relative_error_pct is None
    assert d_a.flow_balance.status == "balanced"

    # (b) 只有期初预装件出界：没有进入时间戳，样本覆盖不足，按反推口径处理
    graph_b = _preloaded_line()
    sim_b = run_discrete_simulation(graph_b, 80.0, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0, replications=1))
    mfg = sim_b.flow_boundaries["manufacturing"]
    d_b = compute_flow_diagnostics(graph_b, 80.0, AVAIL, simulation=sim_b)

    assert mfg.lead_time_basis == "inferred_littles_law"
    assert mfg.ct_sample_count == 0
    assert mfg.ct_sample_coverage == 0.0
    assert mfg.exits_count > 0
    assert d_b.littles_law.status == "skipped_inferred_ct"
    assert d_b.littles_law.relative_error_pct is None
    assert d_b.flow_balance.status == "balanced"


# ---------- 流动时间样本部分覆盖：仍做独立检验并披露覆盖率 ----------


def test_partial_ct_sample_coverage_still_checks_and_discloses():
    """期初预装件占多数时样本覆盖不足，但样本仍是独立观测：照常检验并披露覆盖率。"""
    graph = _serial_line([360, 180, 180, 180, 180], buffer_qty={"b1": 2000.0})
    sim = run_discrete_simulation(graph, 120.0, AVAIL, _cfg())
    mfg = sim.flow_boundaries["manufacturing"]
    d = compute_flow_diagnostics(graph, 120.0, AVAIL, simulation=sim)

    assert mfg.ct_sample_count > 0
    assert 0.0 < mfg.ct_sample_coverage < 0.9
    assert mfg.lead_time_basis == "observed"
    assert d.littles_law.status == "transient_drift"
    assert d.littles_law.ct_sample_coverage == pytest.approx(mfg.ct_sample_coverage)
    assert "样本覆盖" in d.littles_law.explanation


# ---------- G16：非零库存的不同测量区间 ----------


def test_g16_measurement_range_identity_and_end_buffer_exclusion():
    graph = _serial_line([360, 360, 360], buffer_qty={"b1": 50, "b2": 30})
    _set_measurement(graph, {"b1": "start", "b2": "end"})
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=6.0, warmup_days=2.0, replications=2))
    custom = sim.flow_boundaries["custom_range"]
    mfg = sim.flow_boundaries["manufacturing"]

    assert custom.start_node_id == "b1"
    assert custom.end_node_id == "b2"
    # 终点为缓冲时，该缓冲的队列不计入边界
    assert custom.included_node_ids == ["b1", "p2"]
    assert mfg.included_node_ids == ["b1", "b2", "p1", "p2", "p3"]

    b1 = next(b for b in sim.buffer_metrics if b.node_id == "b1")
    b2 = next(b for b in sim.buffer_metrics if b.node_id == "b2")
    assert b1.avg_wip > 0
    assert b2.avg_wip > 0
    # 起点缓冲队列 + 边界内在机件计入；终点缓冲队列不计入
    assert custom.wip_buffer_avg == pytest.approx(b1.avg_wip, rel=0.05)
    assert custom.wip_in_process_avg == pytest.approx(1.0, abs=0.1)
    assert custom.wip_total_avg == pytest.approx(b1.avg_wip + 1.0, rel=0.05)
    assert custom.wip_total_avg < mfg.wip_total_avg
    # 进入终点缓冲即出界
    assert custom.exits_count == pytest.approx(mfg.exits_count)

    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim, boundary="custom_range")
    assert d.data_source_mode == "simulation"
    assert d.boundary_fallback_reason is None
    assert d.flow_balance.status == "balanced"
    assert d.littles_law.status == "consistent"


# ---------- G12：输入版本隔离（快照 / 指纹匹配 / 未核验）与旧口径结果隔离 ----------


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_vsm_v111.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def _first_alt(client: TestClient) -> dict[str, Any]:
    projects = client.get("/api/projects").json()
    return projects[0]["alternatives"][0]


def _simulate(client: TestClient, alt_id: str) -> str:
    sim = client.post(
        f"/api/alternatives/{alt_id}/simulate",
        json={"sim_days": 6, "warmup_days": 1, "replications": 2, "base_seed": 42},
    )
    assert sim.status_code == 201, sim.text
    return sim.json()["id"]


def _diagnose(client: TestClient, alt_id: str, **body: Any) -> dict[str, Any]:
    resp = client.post(f"/api/alternatives/{alt_id}/flow-diagnostics", json=body or {"boundary": "manufacturing"})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _bump_first_process_cycle(client: TestClient, alt_id: str, factor: float = 2.0) -> dict[str, Any]:
    """修改当前画布上第一道工序的周期时间，返回修改后的图谱。"""
    alt = client.get(f"/api/alternatives/{alt_id}").json()
    graph = alt["graph"]
    proc = next(n for n in graph["nodes"] if n["type"] == "process")
    proc["data"]["cycleTimeSec"] = float(proc["data"]["cycleTimeSec"]) * factor
    resp = client.put(f"/api/alternatives/{alt_id}", json={"graph": graph})
    assert resp.status_code == 200, resp.text
    return graph


def test_g12_snapshot_basis_survives_canvas_change(client: TestClient):
    alt = _first_alt(client)
    alt_id = alt["id"]
    _simulate(client, alt_id)

    same = _diagnose(client, alt_id)
    assert same["static_basis"] == "snapshot"
    assert same["input_changed_reasons"] == []
    assert same["data_source_note"] is None
    assert same["simulation_graph_changed"] is False

    graph = _bump_first_process_cycle(client, alt_id, factor=2.0)
    changed = _diagnose(client, alt_id)
    assert changed["static_basis"] == "snapshot"
    assert "图谱结构已变更" in changed["input_changed_reasons"]
    assert changed["simulation_graph_changed"] is True
    assert changed["data_source_note"]
    # 静态基准仍按快照输入计算，不与当前画布混合
    assert changed["core"]["t0_eff_days"] == pytest.approx(same["core"]["t0_eff_days"])
    assert changed["core"]["rb_per_day"] == pytest.approx(same["core"]["rb_per_day"])
    current = compute_flow_diagnostics(
        VsmGraph.model_validate(graph),
        alt["customer_demand_per_day"],
        alt["available_time_sec_per_day"],
    )
    assert current.core.t0_eff_days > changed["core"]["t0_eff_days"]


def test_g12_without_snapshot_uses_fingerprint_or_marks_unverified(client: TestClient):
    alt = _first_alt(client)
    alt_id = alt["id"]
    run_id = _simulate(client, alt_id)

    with get_session_factory()() as db:
        run = db.get(SimulationRun, run_id)
        assert run is not None and run.snapshot_id
        run.snapshot_id = None
        db.commit()

    matched = _diagnose(client, alt_id)
    assert matched["static_basis"] == "fingerprint_matched"
    assert matched["input_changed_reasons"] == []

    _bump_first_process_cycle(client, alt_id, factor=2.0)
    unverified = _diagnose(client, alt_id)
    assert unverified["static_basis"] == "current_unverified"
    assert unverified["data_source_note"]
    assert unverified["input_changed_reasons"] == []
    assert unverified["simulation_graph_changed"] is False


def test_old_basis_record_is_not_reused_as_new_basis(client: TestClient):
    alt = _first_alt(client)
    alt_id = alt["id"]
    run_id = _simulate(client, alt_id)

    with get_session_factory()() as db:
        run = db.get(SimulationRun, run_id)
        assert run is not None
        raw = json.loads(run.result_json)
        raw["flow_metrics_basis"] = "v1.1_boundary_aligned"
        run.result_json = json.dumps(raw, ensure_ascii=False)
        db.commit()

    body = _diagnose(client, alt_id)
    assert body["data_source_mode"] == "simulation"
    assert body["core"]["in_process_basis"] == "legacy"
    assert body["flow_balance"]["status"] == "skipped_legacy_sim"
    assert body["littles_law"]["status"] == "skipped_legacy_sim"
    assert body["littles_law"]["relative_error_pct"] is None


# ---------- REST 与 MCP 共用同一服务 ----------


def test_rest_and_mcp_share_the_same_diagnostics(client: TestClient):
    from backend.mcp_server import DiagnoseFlowPhysicsIn, tool_diagnose_flow_physics

    alt = _first_alt(client)
    alt_id = alt["id"]
    _simulate(client, alt_id)

    rest = _diagnose(client, alt_id, boundary="manufacturing")
    mcp = tool_diagnose_flow_physics(DiagnoseFlowPhysicsIn(alternative_id=alt_id, boundary="manufacturing"))

    for key in (
        "boundary",
        "data_source_mode",
        "static_basis",
        "simulation_run_id",
        "simulation_graph_changed",
        "input_changed_reasons",
        "data_source_note",
        "unit_basis_note",
    ):
        assert mcp[key] == rest[key], key
    assert mcp["core"] == rest["core"]
    assert mcp["flow_balance"] == rest["flow_balance"]
    assert mcp["littles_law"] == rest["littles_law"]
    assert mcp["findings"] == rest["findings"]

    with pytest.raises(ValueError):
        tool_diagnose_flow_physics(
            DiagnoseFlowPhysicsIn(alternative_id=alt_id, simulation_run_id="not-a-run")
        )
