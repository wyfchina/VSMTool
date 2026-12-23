"""V1.1.1 独立审核整改黄金案例（G12b / G13b / G15b / G16b / G20 / G21 / G22 / G23）。

审核要求：先写反例测试确认能复现问题，再修复实现；不修改既有 172 项测试的业务断言。
对应 docs/factory-physics-dev-plan.md 的「V1.1.1 独立审核整改」章节：
- T1.9  G12b 无输入快照且输入未核验时禁止跨版本混算
- T1.10 G20 / G21 仿真覆盖工时、快照工时与前端换算统一
- T1.11 G16b 连续缓冲区跨界流出计数（工序直入终点缓冲 / 缓冲直转 / 阻塞解除 / 不重复计数）
- T1.12 G15b 无流动时间样本时 P50 / P95 返回 null
- T1.13 G13b 合格 / 报废 / 全部离界件三类 CT 与样本量真正分离
- T1.14 G22  低样本覆盖率与检验结论可信度分离
- T1.15 G23  BOM 独立子段统一使用该子段实际零件单位

V1.1.1 收尾复审整改（不阻塞验收、提交前处理）：
- 复审 A：有效工时唯一规则 = 该次仿真实际采用的有效工时优先
- 复审 B：旧口径（legacy）仿真只读展示，不参与当前基准比较与动态诊断
- 复审 C：显式传入 ``simulation_run_id`` 时必须 ``status == completed`` 且结果非空
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# 复用既有黄金案例的图谱构造与确定性仿真配置（tests 目录无 __init__.py，pytest prepend 模式可直接导入）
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
from test_factory_physics_v111_golden import (
    _bump_first_process_cycle,
    _diagnose,
    _first_alt,
    _preloaded_line,
    _scrap_line,
    _set_measurement,
    _simulate,
)

from backend.app import create_app
from backend.db import get_session_factory
from backend.factory_physics import compute_flow_diagnostics
from backend.models import SimulationRun
from backend.routes import _load_stored_sim_result
from backend.schemas import VsmGraph
from backend.sim_engine import run_discrete_simulation

# ---------- 图谱构造 ----------


def _chain_line(b2_cap: float | None = None) -> VsmGraph:
    """供应商 → P1 → B1 → B2 → P2 → 客户：两个缓冲区连续连接（审核 P0-03 复现模型）。"""
    nodes = [
        _supplier("sup", batch=100000.0),
        _process("p1", 360),
        _buffer("b1", 0),
        _buffer("b2", 0),
        _process("p2", 360),
        _customer("cust"),
    ]
    if b2_cap is not None:
        nodes[3]["data"]["maxCapacity"] = b2_cap
    edges = [
        _edge("e1", "sup", "p1"),
        _edge("e2", "p1", "b1"),
        _edge("e3", "b1", "b2"),
        _edge("e4", "b2", "p2"),
        _edge("e5", "p2", "cust"),
    ]
    return VsmGraph.model_validate({"nodes": nodes, "edges": edges})


def _scrap_without_good_output_line() -> VsmGraph:
    """前道良率 50% 持续报废，末端工序周期远超统计窗口：窗口内只有报废离界件。"""
    p1 = _process("p1", 360)
    p1["data"]["yieldPct"] = 50
    nodes = [
        _supplier("sup", batch=100000.0),
        p1,
        _buffer("b1", 0),
        _process("p2", 400000),
        _customer("cust"),
    ]
    edges = [
        _edge("e1", "sup", "p1"),
        _edge("e2", "p1", "b1"),
        _edge("e3", "b1", "p2"),
        _edge("e4", "p2", "cust"),
    ]
    return VsmGraph.model_validate({"nodes": nodes, "edges": edges})


def _ideal_line() -> VsmGraph:
    """审核 P0-02 复现模型：单工序 360 秒、无故障无波动的理想生产线。"""
    graph = _serial_line([360])
    for node in graph.nodes:
        if node.type == "supplier":
            node.data["batchSize"] = 200.0
    return graph


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_vsm_v111_audit.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


# ---------- T1.11 / G16b：连续缓冲区跨界流出计数 ----------


def test_g16b_process_into_end_buffer_counts_exit():
    """工序直接进入终点缓冲区：进入该缓冲即出界。"""
    graph = _chain_line()
    _set_measurement(graph, {"p1": "start", "b1": "end"})
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0, replications=1))
    st = sim.flow_boundaries["custom_range"]
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim, boundary="custom_range")

    assert st.exits_count > 0
    assert st.exits_count == pytest.approx(st.entries_count, abs=1.0)
    assert d.flow_balance.status == "balanced"
    assert d.flow_balance.residual_units == pytest.approx(0.0, abs=1e-6)
    assert d.littles_law.status != "inconsistent"


def test_g16b_buffer_to_buffer_transfer_counts_exit():
    """连续缓冲区直接转移：B1 → B2 的转移必须计入以 B2 为终点的出界。"""
    graph = _chain_line()
    _set_measurement(graph, {"p1": "start", "b2": "end"})
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0, replications=1))
    st = sim.flow_boundaries["custom_range"]
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim, boundary="custom_range")

    assert st.exits_count > 0
    assert st.exits_count == pytest.approx(st.entries_count, abs=1.0)
    # WIP_期初 + 流入 − 流出 − 报废 = WIP_期末
    assert d.flow_balance.status == "balanced"
    assert d.flow_balance.residual_units == pytest.approx(0.0, abs=1e-6)
    assert d.littles_law.status != "inconsistent"


def test_g16b_capacity_limited_end_buffer_counts_each_exit_once():
    """终点缓冲区容量受限：缓冲已满时不得转移，已到达的件必须计数且不重复。

    T2.0 修复后下游工序会从终点缓冲取料，因此统计期内到达件数会超过缓冲容量 5；
    这里验证「不漏记、不重复、守恒成立」，下游是否继续加工由 T2.0 回归用例单独断言。
    """
    graph = _chain_line(b2_cap=5.0)
    _set_measurement(graph, {"p1": "start", "b2": "end"})
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=2.0, warmup_days=0.0, replications=1))
    st = sim.flow_boundaries["custom_range"]
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim, boundary="custom_range")

    # 每个离界件只记录一次：流出件数不超过「期初在制品 + 本期流入」
    assert st.exits_count > 0
    assert st.exits_count <= st.wip_window_start + st.entries_count + 1e-6
    assert d.flow_balance.status == "balanced"
    assert d.flow_balance.residual_units == pytest.approx(0.0, abs=1e-6)


# ---------- T2.0：缓冲 → 缓冲转移后必须触发下游工序投料 ----------


def test_t20_buffer_to_buffer_feeds_downstream_process():
    """连续缓冲区（B1 → B2）转移落地后，下游工序 P2 必须继续加工并把件送到客户。"""
    graph = _chain_line()
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=4.0, warmup_days=1.0, replications=1))
    p2 = next(pm for pm in sim.process_metrics if pm.node_id == "p2")

    # 修复前 P2 永不取料（completed_units == 0），修复后必须真实加工
    assert p2.completed_units > 0
    assert sim.avg_daily_throughput > 0
    assert sim.total_completed_units > 0

    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim)
    assert d.flow_balance.status == "balanced"
    assert d.flow_balance.residual_units == pytest.approx(0.0, abs=1e-6)
    assert d.littles_law.status != "inconsistent"


def test_t20_capacity_limited_buffer_keeps_flowing():
    """容量受限的连续缓冲区：下游取料后终点缓冲持续有件到达，且不重复计数。"""
    graph = _chain_line(b2_cap=5.0)
    _set_measurement(graph, {"p1": "start", "b2": "end"})
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=2.0, warmup_days=0.0, replications=1))
    st = sim.flow_boundaries["custom_range"]
    p2 = next(pm for pm in sim.process_metrics if pm.node_id == "p2")

    # 容量 5 的终点缓冲在统计期内到达件数必须超过容量（下游持续取料）
    assert st.exits_count > 5.0
    assert p2.completed_units > 0
    # 不重复计数
    assert st.exits_count <= st.wip_window_start + st.entries_count + 1e-6


# ---------- T1.12 / G15b：无样本时不得给出分位数 ----------


def test_g15b_no_samples_returns_null_quantiles():
    """只有预装件出界（有流出、无样本）：平均 CT 可反推，P50 / P95 必须为空。"""
    graph = _preloaded_line()
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0, replications=1))
    mfg = sim.flow_boundaries["manufacturing"]
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim)

    assert mfg.lead_time_basis == "inferred_littles_law"
    assert mfg.ct_sample_count == 0
    assert mfg.exits_count > 0
    assert mfg.avg_ct_days is not None and mfg.avg_ct_days > 0
    assert mfg.p50_ct_days is None
    assert mfg.p95_ct_days is None
    # 不得把全部离界件的 CT 直接填入缺少样本的合格品 CT
    assert mfg.avg_ct_good_days is None
    assert mfg.p95_ct_good_days is None
    assert d.core.ct_days is None
    assert d.core.ct_p95_days is None
    assert d.littles_law.status == "skipped_inferred_ct"


def test_g15b_no_output_returns_null_ct():
    """统计期内没有离界件：平均 CT 与分位数都为空。"""
    graph = _serial_line([432000.0])
    sim = run_discrete_simulation(graph, 5.0, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0, replications=1))
    mfg = sim.flow_boundaries["manufacturing"]

    assert mfg.lead_time_basis == "no_output"
    assert mfg.avg_ct_days is None
    assert mfg.p50_ct_days is None
    assert mfg.p95_ct_days is None


# ---------- T1.13 / G13b：合格 / 报废 / 全部离界件三类统计分离 ----------


def test_g13b_three_way_ct_and_sample_counts():
    graph = _scrap_line()
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=6.0, warmup_days=2.0, replications=2))
    mfg = sim.flow_boundaries["manufacturing"]
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim)

    assert mfg.ct_sample_good_count > 0
    assert mfg.ct_sample_scrap_count > 0
    assert mfg.ct_sample_count == mfg.ct_sample_good_count + mfg.ct_sample_scrap_count
    assert mfg.avg_ct_good_days is not None
    assert mfg.avg_ct_scrap_days is not None
    assert mfg.p95_ct_scrap_days is not None
    # TH_all = TH_good + TH_scrap
    assert mfg.outflow_per_day == pytest.approx(mfg.throughput_per_day + mfg.scrap_out_per_day)
    # 样本完整时 CT_all 为按样本量加权
    weighted = (
        mfg.ct_sample_good_count * mfg.avg_ct_good_days
        + mfg.ct_sample_scrap_count * mfg.avg_ct_scrap_days
    ) / mfg.ct_sample_count
    assert mfg.avg_ct_days == pytest.approx(weighted, rel=1e-9)
    # 诊断响应同样保留报废件 CT 与三类样本量
    assert d.flow_balance.avg_ct_scrap_days == pytest.approx(mfg.avg_ct_scrap_days)
    assert d.flow_balance.ct_sample_good_count == mfg.ct_sample_good_count
    assert d.flow_balance.ct_sample_scrap_count == mfg.ct_sample_scrap_count
    assert d.flow_balance.ct_sample_all_count == mfg.ct_sample_count


def test_g13b_group_without_samples_keeps_null_ct():
    """合格群体没有样本时，其流动时间保持为空，不得用报废件样本兜底。"""
    graph = _scrap_without_good_output_line()
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=4.0, warmup_days=1.0, replications=1))
    mfg = sim.flow_boundaries["manufacturing"]

    assert mfg.ct_sample_scrap_count > 0
    assert mfg.ct_sample_good_count == 0
    assert mfg.avg_ct_scrap_days is not None
    assert mfg.p95_ct_scrap_days is not None
    assert mfg.avg_ct_good_days is None
    assert mfg.p95_ct_good_days is None
    # 全部离界件样本此时只来自报废件
    assert mfg.ct_sample_count == mfg.ct_sample_scrap_count
    assert mfg.avg_ct_days == pytest.approx(mfg.avg_ct_scrap_days)
    assert mfg.exits_count == pytest.approx(0.0)


# ---------- T1.14 / G22：低覆盖率与结论可信度分离 ----------


def test_g22_low_coverage_marks_evidence_insufficient():
    """审核 P1-03 反例：覆盖率 0.6%、误差 0.0% 时不得给出稳态 / 不一致结论。"""
    graph = _serial_line([360, 360], buffer_qty={"b1": 238.0})
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0, replications=1))
    mfg = sim.flow_boundaries["manufacturing"]
    d = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim)

    assert 0.0 < mfg.ct_sample_coverage < 0.9
    assert d.littles_law.status == "insufficient_evidence"
    assert d.littles_law.evidence_quality == "limited"
    assert d.littles_law.conclusion_reliable is False
    # 参考误差仍可展示，但必须标记证据不足
    assert d.littles_law.relative_error_pct is not None
    assert d.littles_law.ct_sample_coverage == pytest.approx(mfg.ct_sample_coverage)
    assert "证据不足" in d.littles_law.explanation
    # 不得给出稳态结论（仅允许出现在「不据此给出…」的否定表述中）
    assert "基本处于稳态" not in d.littles_law.explanation
    assert "尚未达到稳态" not in d.littles_law.explanation


def test_g22_direct_wip_drift_keeps_transient_drift():
    """覆盖率不足但期初 / 期末在制品有明显漂移时，仍可依据直接证据给出 transient_drift。"""
    graph = _serial_line([360, 180, 180, 180, 180], buffer_qty={"b1": 2000.0})
    sim = run_discrete_simulation(graph, 120.0, AVAIL, _cfg())
    d = compute_flow_diagnostics(graph, 120.0, AVAIL, simulation=sim)

    assert d.littles_law.status == "transient_drift"
    assert d.littles_law.evidence_quality == "limited"
    assert d.littles_law.conclusion_reliable is True
    assert "non_steady_diverging" in {f.code for f in d.findings}


# ---------- T1.15 / G23：BOM 独立子段使用实际零件单位 ----------


def test_g23_bom_subrange_uses_local_part_units():
    graph = _g5_graph()
    _set_measurement(graph, {"b-shell": "start", "p-prep": "end"})
    sim = run_discrete_simulation(graph, 200.0, AVAIL, _cfg(sim_days=10.0, warmup_days=2.0, replications=2))
    d = compute_flow_diagnostics(
        graph,
        200.0,
        AVAIL,
        simulation=sim,
        boundary="custom_range",
        subrange_start_id="b-shell",
        subrange_end_id="p-prep",
    )

    assert d.data_source_mode == "simulation"
    assert d.flow_balance.status == "balanced"
    assert d.littles_law.status not in {"skipped_incompatible_units", "inconsistent"}
    assert "零件" in d.unit_basis_note
    assert d.applicability.level != "restricted"
    # WIP 与「吞吐 × 流动时间」必须同单位（审核实测相差 2 倍）
    assert d.core.ct_days is not None
    assert d.core.wip_units == pytest.approx(d.core.th_per_day * d.core.ct_days, rel=0.05)


def test_g23_bom_subrange_static_demand_is_converted_to_parts():
    graph = _g5_graph()
    d = compute_flow_diagnostics(
        graph,
        200.0,
        AVAIL,
        boundary="custom_range",
        subrange_start_id="b-shell",
        subrange_end_id="p-prep",
    )

    assert d.applicability.level != "restricted"
    assert "零件" in d.unit_basis_note
    # 壳体支路 480 件/天（零件口径），需求 200 成品 × 2 = 400 件/天
    assert d.core.rb_per_day == pytest.approx(480.0, rel=0.01)
    assert d.core.boundary_demand_per_day == pytest.approx(400.0, rel=0.01)
    assert d.core.th_per_day == pytest.approx(400.0, rel=0.01)


# ---------- T1.10 / G20、G21：统一有效工作时间 ----------


def test_g20_ideal_line_uses_simulation_override_hours():
    """默认 8 小时、仿真覆盖 4 小时：r_b = 4×3600/360 = 40 件/天，TH/r_b ≈ 100%。"""
    graph = _ideal_line()
    sim = run_discrete_simulation(
        graph,
        40.0,
        AVAIL,
        _cfg(sim_days=4.0, warmup_days=1.0, replications=1),
        daily_working_sec_override=14400.0,
    )
    d = compute_flow_diagnostics(
        graph, 40.0, AVAIL, simulation=sim, effective_available_time_sec_per_day=14400.0
    )

    assert d.effective_available_time_sec_per_day == pytest.approx(14400.0)
    assert d.core.rb_per_day == pytest.approx(40.0, rel=1e-6)
    assert d.core.th_per_day == pytest.approx(40.0, rel=0.05)
    assert d.core.th_to_rb_ratio == pytest.approx(1.0, abs=0.05)
    # 理论加工时间与流动时间换算同样使用 4 小时
    assert d.core.t0_eff_days == pytest.approx(360.0 / 14400.0, rel=1e-6)


def test_g20_rest_service_reports_effective_hours(client: TestClient):
    """REST 服务必须返回并使用仿真覆盖后的有效工作时间。"""
    alt = _first_alt(client)
    alt_id = alt["id"]
    proj_id = alt["project_id"]

    cal = client.post(
        f"/api/projects/{proj_id}/shift-calendars",
        json={
            "name": "半日班（4 小时）",
            "workdays_per_week": 5,
            "active_days": [1, 2, 3, 4, 5],
            "shifts": [{"start_hour": 8.0, "end_hour": 12.0, "pause_minutes": 0.0}],
        },
    )
    assert cal.status_code == 201, cal.text
    cal_id = cal.json()["id"]
    assert cal.json()["daily_working_sec"] == pytest.approx(14400.0)

    sim = client.post(
        f"/api/alternatives/{alt_id}/simulate",
        json={
            "sim_days": 6,
            "warmup_days": 1,
            "replications": 2,
            "base_seed": 42,
            "shift_calendar_id": cal_id,
        },
    )
    assert sim.status_code == 201, sim.text

    body = _diagnose(client, alt_id)
    assert body["effective_available_time_sec_per_day"] == pytest.approx(14400.0)

    cals = client.get(f"/api/projects/{proj_id}/shift-calendars").json()
    cal_map = {c["id"]: c["daily_working_sec"] for c in cals}
    alt_detail = client.get(f"/api/alternatives/{alt_id}").json()
    graph = VsmGraph.model_validate(alt_detail["graph"])
    demand = alt_detail["customer_demand_per_day"]
    eff = compute_flow_diagnostics(graph, demand, 14400.0, shift_calendars=cal_map)
    default = compute_flow_diagnostics(graph, demand, 28800.0, shift_calendars=cal_map)

    assert body["core"]["rb_per_day"] == pytest.approx(eff.core.rb_per_day, rel=1e-6)
    assert body["core"]["t0_eff_days"] == pytest.approx(eff.core.t0_eff_days, rel=1e-6)
    # 不得仍按默认 8 小时计算
    assert abs(body["core"]["rb_per_day"] - default.core.rb_per_day) > 1.0


def test_g21_canvas_hours_change_keeps_historical_hours(client: TestClient):
    """仿真完成后修改画布工作时间，历史诊断仍按快照工时计算。"""
    alt = _first_alt(client)
    alt_id = alt["id"]
    _simulate(client, alt_id)

    before = _diagnose(client, alt_id)
    assert before["static_basis"] == "snapshot"

    resp = client.put(f"/api/alternatives/{alt_id}", json={"available_time_sec_per_day": 14400.0})
    assert resp.status_code == 200, resp.text

    after = _diagnose(client, alt_id)
    assert after["static_basis"] == "snapshot"
    assert after["effective_available_time_sec_per_day"] == pytest.approx(
        before["effective_available_time_sec_per_day"]
    )
    assert after["core"]["rb_per_day"] == pytest.approx(before["core"]["rb_per_day"], rel=1e-9)
    assert after["core"]["t0_eff_days"] == pytest.approx(before["core"]["t0_eff_days"], rel=1e-9)
    assert after["core"]["th_per_day"] == pytest.approx(before["core"]["th_per_day"], rel=1e-9)
    assert after["input_changed_reasons"]


# ---------- T1.9 / G12b：无快照且未核验时禁止跨版本混算 ----------


def test_g12b_unverified_input_bans_cross_version_comparison(client: TestClient):
    alt = _first_alt(client)
    alt_id = alt["id"]
    run_id = _simulate(client, alt_id)

    with get_session_factory()() as db:
        run = db.get(SimulationRun, run_id)
        assert run is not None and run.snapshot_id
        run.snapshot_id = None
        db.commit()

    # 修改画布：第一道工序周期 ×10，使当前画布与历史仿真输入不一致
    _bump_first_process_cycle(client, alt_id, factor=10.0)
    body = _diagnose(client, alt_id)

    assert body["static_basis"] == "current_unverified"
    assert body["simulation_graph_changed"] is False
    assert body["data_source_note"]
    # 禁止把历史仿真运行点与当前画布静态基准混算
    assert body["data_source_mode"] == "static_estimate"
    assert body["core"]["in_process_basis"] != "simulation"
    assert body["flow_balance"]["status"] == "skipped_static"
    assert body["littles_law"]["status"] == "skipped_static"
    # 静态吞吐不得超过当前画布瓶颈上限（历史吞吐不得参与）
    assert body["core"]["th_per_day"] <= body["core"]["rb_per_day"] + 1e-6
    # 禁止基准优劣评级
    bench = body["benchmark_at_current_wip"]
    assert bench is None or (
        bench["position_level"] == "near" and "不作运行优劣判断" in bench["position_label"]
    )
    # 禁止依赖两套输入的诊断
    codes = {f["code"] for f in body["findings"]}
    assert not (
        codes
        & {
            "over_release_high_wip",
            "demand_constrained_excess_wip",
            "flow_balance_broken",
            "downstream_blocking",
            "under_wip_starvation",
            "unbalanced_wip_starvation",
        }
    )


# ---------- 复审 A：有效工时唯一规则（该次仿真实际采用的有效工时优先） ----------


def test_review_a_simulation_hours_win_over_snapshot_hours(client: TestClient):
    """快照按日历查到的覆盖工时与结果字段不一致时，以该次仿真实际采用的有效工时为准。"""
    alt = _first_alt(client)
    alt_id = alt["id"]
    proj_id = alt["project_id"]

    cal = client.post(
        f"/api/projects/{proj_id}/shift-calendars",
        json={
            "name": "半日班（4 小时）",
            "workdays_per_week": 5,
            "active_days": [1, 2, 3, 4, 5],
            "shifts": [{"start_hour": 8.0, "end_hour": 12.0, "pause_minutes": 0.0}],
        },
    )
    assert cal.status_code == 201, cal.text
    cal_id = cal.json()["id"]
    assert cal.json()["daily_working_sec"] == pytest.approx(14400.0)

    sim = client.post(
        f"/api/alternatives/{alt_id}/simulate",
        json={
            "sim_days": 6,
            "warmup_days": 1,
            "replications": 2,
            "base_seed": 42,
            "shift_calendar_id": cal_id,
        },
    )
    assert sim.status_code == 201, sim.text
    run_id = sim.json()["id"]

    with get_session_factory()() as db:
        run = db.get(SimulationRun, run_id)
        assert run is not None and run.snapshot_id
        # 结果字段记录的是该次仿真实际采用的工时
        assert json.loads(run.result_json)["daily_working_sec"] == pytest.approx(14400.0)

    # 事后把同一个班次日历改成 6 小时：快照按日历查到的覆盖工时变成 21600，
    # 但该次仿真实际采用的是 14400，诊断必须以仿真实际工时为准。
    upd = client.put(
        f"/api/shift-calendars/{cal_id}",
        json={"shifts": [{"start_hour": 8.0, "end_hour": 14.0, "pause_minutes": 0.0}]},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["daily_working_sec"] == pytest.approx(21600.0)

    body = _diagnose(client, alt_id)
    assert body["static_basis"] == "snapshot"
    assert body["effective_available_time_sec_per_day"] == pytest.approx(14400.0)


# ---------- 复审 B：旧口径（legacy）仿真只读展示 ----------


_DYNAMIC_FINDING_CODES = {
    "over_release_high_wip",
    "unbalanced_wip_starvation",
    "downstream_blocking",
    "under_wip_starvation",
    "demand_constrained_excess_wip",
}


def _as_legacy_result(sim):
    """去掉 V1.1 口径字段，得到旧口径历史结果（与既有 golden 用例同一写法）。"""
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
    return _load_stored_sim_result(raw)


def test_review_b_legacy_sim_is_read_only():
    """旧口径结果不参与当前基准比较，也不参与瓶颈 / 过量投料 / 阻塞 / 饥饿等动态诊断。"""
    graph = _serial_line([360, 180, 180, 180, 180], buffer_qty={"b1": 2000.0})
    sim = run_discrete_simulation(graph, 120.0, AVAIL, _cfg())

    # 对照：同一份数据按新口径结果会给出动态诊断并参与基准比较
    d_new = compute_flow_diagnostics(graph, 120.0, AVAIL, simulation=sim)
    assert {f.code for f in d_new.findings} & _DYNAMIC_FINDING_CODES
    assert d_new.benchmark_at_current_wip is not None

    legacy = _as_legacy_result(sim)
    assert legacy.flow_metrics_basis == "legacy_buffer_only"
    d = compute_flow_diagnostics(graph, 120.0, AVAIL, simulation=legacy)

    assert d.data_source_mode == "simulation"
    assert d.core.in_process_basis == "legacy"
    # 不参与当前基准比较
    assert d.benchmark_at_current_wip is None
    # 不参与动态诊断
    assert not ({f.code for f in d.findings} & _DYNAMIC_FINDING_CODES)
    # 主指标仍可只读展示，检验照旧跳过
    assert d.core.th_per_day > 0
    assert d.flow_balance.status == "skipped_legacy_sim"
    assert d.littles_law.status == "skipped_legacy_sim"


def test_review_b_legacy_record_via_rest(client: TestClient):
    """REST 路径：同一记录按新口径会触发动态诊断，改成旧口径后诊断与基准都停用。"""
    alt = _first_alt(client)
    alt_id = alt["id"]
    run_id = _simulate(client, alt_id)

    new_basis = _diagnose(client, alt_id)
    assert new_basis["core"]["in_process_basis"] != "legacy"
    assert {f["code"] for f in new_basis["findings"]} & _DYNAMIC_FINDING_CODES
    assert new_basis["benchmark_at_current_wip"] is not None

    with get_session_factory()() as db:
        run = db.get(SimulationRun, run_id)
        assert run is not None
        raw = json.loads(run.result_json)
        raw["flow_metrics_basis"] = "v1.1_boundary_aligned"
        run.result_json = json.dumps(raw, ensure_ascii=False)
        db.commit()

    legacy = _diagnose(client, alt_id)
    assert legacy["data_source_mode"] == "simulation"
    assert legacy["core"]["in_process_basis"] == "legacy"
    assert legacy["benchmark_at_current_wip"] is None
    assert not ({f["code"] for f in legacy["findings"]} & _DYNAMIC_FINDING_CODES)


# ---------- 复审 C：显式仿真运行 ID 必须已完成且结果非空 ----------


def test_review_c_explicit_run_id_requires_completed(client: TestClient):
    alt = _first_alt(client)
    alt_id = alt["id"]
    run_id = _simulate(client, alt_id)

    ok = _diagnose(client, alt_id, simulation_run_id=run_id)
    assert ok["data_source_mode"] == "simulation"

    for status in ("running", "failed"):
        with get_session_factory()() as db:
            run = db.get(SimulationRun, run_id)
            assert run is not None
            run.status = status
            db.commit()
        resp = client.post(
            f"/api/alternatives/{alt_id}/flow-diagnostics",
            json={"boundary": "manufacturing", "simulation_run_id": run_id},
        )
        assert resp.status_code == 404, resp.text
        assert status in resp.json()["detail"]

    with get_session_factory()() as db:
        run = db.get(SimulationRun, run_id)
        assert run is not None
        run.status = "completed"
        run.result_json = "{}"
        db.commit()

    resp = client.post(
        f"/api/alternatives/{alt_id}/flow-diagnostics",
        json={"boundary": "manufacturing", "simulation_run_id": run_id},
    )
    assert resp.status_code == 404, resp.text
    assert "结果" in resp.json()["detail"]

    # 默认口径只取已完成且有结果的记录：唯一记录结果为空时按静态口径估算，不再解析空结果
    implicit = _diagnose(client, alt_id)
    assert implicit["data_source_mode"] == "static_estimate"


def test_review_c_mcp_reports_reason_for_unfinished_run(client: TestClient):
    from backend.mcp_server import DiagnoseFlowPhysicsIn, tool_diagnose_flow_physics

    alt = _first_alt(client)
    alt_id = alt["id"]
    run_id = _simulate(client, alt_id)

    with get_session_factory()() as db:
        run = db.get(SimulationRun, run_id)
        assert run is not None
        run.status = "running"
        db.commit()

    with pytest.raises(ValueError) as exc:
        tool_diagnose_flow_physics(
            DiagnoseFlowPhysicsIn(alternative_id=alt_id, simulation_run_id=run_id)
        )
    assert "running" in str(exc.value)
