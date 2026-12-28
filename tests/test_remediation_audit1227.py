"""整改 Batch A / Batch B（audit1227）与 Batch C（round2run）缺陷反例固化。

对应 ``docs/factory-physics-remediation-plan.md`` 的 Task A1 ~ A6、Task B1 ~ B5 与
Task C1 ~ C6，以及 ``output/independent-verification-report.md`` 的 P0-01、P0-02、P0-03、
P1-01 ~ P1-09、P2-01 ~ P2-04（共 16 项）与 ``output/independent-verification-report-r2.md``
的 R2-01 ~ R2-06（1×P0、3×P1、2×P2）。输入与 ``output/verify_tmp/audit1227/`` 及
``output/verify_tmp/round2run/`` 下的取证脚本一致，断言只接受整改后的正确口径——
不得为了迁就旧行为而放宽。

Batch D3（2026-12-28）追加：``docs/code-review-findings.md`` 的 #32（客户节点绑定班次
日历后顶层客户节拍仍用方案默认工时）与 #34（修改项目默认工时不同步已有方案且无提示）。

Batch D5（2026-12-28）追加：``docs/code-review-findings.md`` 的 #35（产品族管理缺少编辑
功能）——``PUT /products/{id}`` 的改名冲突（409）、``cascade=true`` 三处引用迁移与键冲突拒绝。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_factory_physics_golden import (
    AVAIL,
    _buffer,
    _customer,
    _edge,
    _g5_graph,
    _process,
    _serial_line,
)
from test_medium_priority import _make_worker_pool_graph

from backend import factory_physics as phy
from backend import routes as backend_routes
from backend.app import create_app
from backend.factory_physics import (
    _check_littles_law,
    _ci95_halfwidth,
    compute_flow_diagnostics,
    run_wip_sweep_experiment,
)
from backend.kpi_engine import calculate_vsm_kpis
from backend.mcp_server import handle_rpc_message
from backend.resilience_engine import run_resilience_analysis
from backend.schemas import (
    DisruptionSpec,
    ResilienceRequest,
    SimulationConfigIn,
    VsmGraph,
    WipSweepApplyRequest,
)
from backend.sim_engine import run_discrete_simulation, validate_sim_inputs

# 审计默认输入：每日 28800 秒、仿真 5 天、预热 1 天、1 次复制、种子 83、零波动、无故障
_AUDIT_BASE = {
    "sim_days": 5.0,
    "warmup_days": 1.0,
    "replications": 1,
    "base_seed": 83,
    "ct_cv": 0.0,
    "enable_breakdowns": False,
}


def _cfg(**kw) -> SimulationConfigIn:
    return SimulationConfigIn(**{**_AUDIT_BASE, **kw})


def _node(graph: VsmGraph, nid: str):
    return next(n for n in graph.nodes if n.id == nid)


def _set_node(graph: VsmGraph, nid: str, **kw) -> VsmGraph:
    _node(graph, nid).data.update(kw)
    return graph


def _add(graph: VsmGraph, nodes: list[dict], edges: list[dict]) -> VsmGraph:
    return VsmGraph.model_validate(
        {"nodes": list(graph.nodes) + nodes, "edges": list(graph.edges) + edges}
    )


def _with_fg_stock(graph: VsmGraph, qty: float) -> VsmGraph:
    """在末端工序与客户之间插入一个带期初库存的成品缓冲（审计 holes95 / fg 构造）。"""
    graph = _add(graph, [_buffer("fg", qty)], [])
    graph.edges[-1].target = "fg"
    return _add(graph, [], [_edge("ff", "fg", "cust")])


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_remediation_audit1227.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


# ---------- A1：P0-01 扫描口径统一到制造边界 ----------


def test_p0_01_sweep_uses_manufacturing_boundary_independent_of_measure_markers():
    """5 道 360 s 串联线、需求 80、上限 5：三种度量点设置下扫描结果必须完全一致。

    审计实测（整改前）：th_mean = 80.2、CT 依次 1.042 / 0.037 / 0.013 天、P95 1.600 / 0.037 / 0.013；
    同次仿真制造边界为 [5.0, 80.0, 0.0625, 0.0625]。
    """
    results = []
    for mode in ("none", "range", "both"):
        graph = _serial_line([360.0] * 5)
        if mode == "range":
            _set_node(graph, "p2", measurementPoint="start")
            _set_node(graph, "p4", measurementPoint="end")
        elif mode == "both":
            _set_node(graph, "p2", measurementPoint="both")
            _node(graph, "p4").data.pop("measurementPoint", None)
        results.append(
            run_wip_sweep_experiment(
                graph=graph,
                customer_demand_per_day=80.0,
                available_time_sec_per_day=AVAIL,
                config=_cfg(),
                wip_points=[5],
            )
        )

    for res in results:
        point = res.points[0]
        assert point.avg_wip_observed == pytest.approx(5.0, abs=1e-6)
        assert point.th_mean == pytest.approx(80.0, abs=1e-6)
        assert point.ct_mean_days == pytest.approx(0.0625, abs=1e-9)
        assert point.ct_p95_days == pytest.approx(0.0625, abs=1e-9)
        assert point.ct_lead_time_basis == "observed"


# ---------- A4：P0-02 期初成品库存不得掩盖稳态产能不足 ----------


def test_p0_02_initial_fg_stock_cannot_mask_steady_capacity_shortfall():
    """需求 120 > 产能 80、期初成品 600、5 天扫描 [1, 2]、三项 99% 目标。

    审计实测（整改前）：5 天窗口内三率全 100%，返回可达区间 [1, 2]；30 天为 44.84 / 44.84 / 91.03。
    """
    graph = _with_fg_stock(_serial_line([360.0]), 600.0)
    res = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=120.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(),
        wip_points=[1, 2],
        target_service_level_pct=99.0,
        target_otd_pct=99.0,
        target_final_delivery_rate_pct=99.0,
    )

    rec = res.recommendation
    assert rec.target_achievable is False
    assert rec.wip_cap_low is None and rec.wip_cap_high is None
    reason = rec.reason or ""
    assert "净消耗" in reason and "成品库存" in reason
    assert "产能" in reason
    assert any(p.sustained_capacity_warning for p in res.points)
    for point in res.points:
        assert point.fg_net_drawdown_units is not None
        assert point.fg_net_drawdown_units > 0

    # 边界：目标低于稳态可覆盖比例（产能覆盖 66.7%、目标仅 50%）时不拦截
    relaxed = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=120.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(),
        wip_points=[1, 2],
        target_service_level_pct=50.0,
    )
    assert relaxed.recommendation.target_achievable is True
    assert all(p.sustained_capacity_warning is False for p in relaxed.points)


# ---------- A4：P0-03 推荐区间不得包含停滞点，上界不得越界 ----------


def test_p0_03_recommendation_excludes_stalled_points_and_clamps_upper_bound():
    """G5 + 600 成品、需求 60、扫描 [3, 4, 5, 6]、目标 95%：区间绝不能包含停滞点 4 / 5。

    审计实测（整改前）：推荐 [3, 4]，而 4 与 5 停滞（TH = 0）。
    """
    graph = _with_fg_stock(_g5_graph(), 600.0)
    res = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=60.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(),
        wip_points=[3, 4, 5, 6],
        target_service_level_pct=95.0,
    )

    stalled_caps = {p.wip_cap for p in res.points if p.stalled}
    assert {4, 5} <= stalled_caps
    tested_caps = {p.wip_cap for p in res.points}
    rec = res.recommendation
    if rec.target_achievable:
        assert rec.wip_cap_low is not None and rec.wip_cap_high is not None
        # 上界必须是已测且非停滞的点，且不得越过任何已测停滞 / 失败点
        assert rec.wip_cap_high in tested_caps
        assert rec.wip_cap_low in tested_caps
        assert not ({rec.wip_cap_low, rec.wip_cap_high} & stalled_caps)
        assert rec.wip_cap_high >= rec.wip_cap_low
        if rec.wip_cap_high == rec.wip_cap_low:
            assert any("仅上限" in note for note in res.notes)
    else:
        assert rec.wip_cap_low is None and rec.wip_cap_high is None

    # 单工序 180 s、扫描 [1000000]、目标 50%：上界不得超过扫描上限
    million = run_wip_sweep_experiment(
        graph=_serial_line([180.0]),
        customer_demand_per_day=80.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(),
        wip_points=[1_000_000],
        target_service_level_pct=50.0,
    )
    assert million.recommendation.target_achievable is True
    assert million.recommendation.wip_cap_high is not None
    assert million.recommendation.wip_cap_high <= 1_000_000


# ---------- A2：P1-01 欠交完成率按未舍入合计判定 ----------


def test_p1_01_backorder_clear_rate_uses_unrounded_totals():
    """单工序 CT 9000、需求 4、3 天无预热、3 次复制、种子 33、波动 0.45、上限 1、门槛 80%。

    审计实测：三次复制发生 / 完成为 [11,10] [12,8] [12,10]，合计 28 / 35 = 80.00% 必须放行；
    整改前用 1 位小数均值（9.3 / 11.7）算出 79.49% → 误判 backorder_incomplete。
    """
    graph = _serial_line([9000.0])
    cfg = _cfg(replications=3, base_seed=33, ct_cv=0.45, warmup_days=0.0, sim_days=3.0)

    sim = run_discrete_simulation(
        graph,
        4.0,
        AVAIL,
        cfg.model_copy(update={"wip_cap_mode": "conwip", "wip_cap_units": 1.0}),
        backorder_grace_days=0.0,
    )
    assert sim.backorder_created_total == 35
    assert sim.backorder_fulfilled_total == 28
    # 展示字段仍是各复制均值（1 位小数），判定必须用未舍入合计
    assert sim.backorder_created_units == pytest.approx(11.7, abs=1e-9)
    assert sim.backorder_fulfilled_units == pytest.approx(9.3, abs=1e-9)

    res = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=4.0,
        available_time_sec_per_day=AVAIL,
        config=cfg,
        wip_points=[1],
        target_service_level_pct=0.0,
        target_final_delivery_rate_pct=50.0,
        backorder_grace_days=0.0,
        min_backorder_clear_rate_pct=80.0,
    )
    point = res.points[0]
    assert point.backorder_incomplete is False
    assert point.backorder_clear_rate_pct == pytest.approx(80.0, abs=1e-9)
    assert res.recommendation.target_achievable is True


# ---------- A2：P1-02 空队列是证据不足，不是 100% ----------


def test_p1_02_empty_grace_cohort_is_insufficient_not_100pct():
    """需求 1、预热 1.1 天、总长 5 天、宽限 3.8 天：队列入样 0 笔。

    审计实测（整改前）：final_delivery_rate_cohort_pct = 100.0，扫描 [2] + 目标 100% 返回可达 [2, 3]。
    """
    graph = _serial_line([360.0])
    sim = run_discrete_simulation(
        graph,
        1.0,
        AVAIL,
        _cfg(warmup_days=1.1, wip_cap_mode="conwip", wip_cap_units=2.0),
        backorder_grace_days=3.8,
    )
    assert sim.backorder_cohort_demand_total == 0
    assert sim.final_delivery_rate_cohort_pct is None

    res = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=1.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(warmup_days=1.1),
        wip_points=[2],
        target_final_delivery_rate_pct=100.0,
        backorder_grace_days=3.8,
    )
    point = res.points[0]
    assert point.final_delivery_rate_cohort_pct is None
    assert point.backorder_cohort_insufficient is True
    assert point.backorder_cohort_demand_units == pytest.approx(0.0, abs=1e-9)
    assert res.recommendation.target_achievable is False
    assert "证据不足" in (res.recommendation.reason or "")


# ---------- A3：P1-03 预热期不再被静默截断到 80% ----------


def test_p1_03_warmup_not_silently_truncated_at_80pct():
    """10 天仿真、预热 9 天、需求 80、单工序 360 s：统计窗口严格 1.0 天、合格产出严格 80 件。

    审计实测（整改前）：window_days = 2.0、exits_count = 160。
    """
    graph = _serial_line([360.0])
    cfg = _cfg(sim_days=10.0, warmup_days=9.0)
    sim = run_discrete_simulation(graph, 80.0, AVAIL, cfg)
    mfg = sim.flow_boundaries["manufacturing"]
    assert mfg.window_days == pytest.approx(1.0, abs=1e-9)
    assert mfg.exits_count == pytest.approx(80.0, abs=1e-6)

    res = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=80.0,
        available_time_sec_per_day=AVAIL,
        config=cfg,
        wip_points=[1],
    )
    assert res.points[0].th_mean == pytest.approx(80.0, abs=1e-6)

    # 绕过 Pydantic（model_copy）直接传入预热 ≥ 总天数必须显式拒绝，不得静默截断
    with pytest.raises(ValueError):
        run_discrete_simulation(graph, 80.0, AVAIL, cfg.model_copy(update={"warmup_days": 10.0}))
    # 正常构造在 Schema 层即被拒绝
    with pytest.raises(ValidationError):
        _cfg(sim_days=5.0, warmup_days=5.0)


# ---------- A5：P1-05 CONWIP 峰值必须捕获装配瞬时高占用 ----------


def test_p1_05_conwip_peak_captures_assembly_transient_high():
    """G5 需求 60、上限 9 与 10：逐事件积分器在 43560–43600 s 观察到 8.5 件占用。

    审计实测（整改前）：系统报 conwip_active_max_units = 8.0；上限 1..10 的合格离界依次为
    0、15、15、0、0、185、200、200、200、200，峰值修复不得改变这些离界数。
    """
    expected_exits = {
        1: 0.0,
        2: 15.0,
        3: 15.0,
        4: 0.0,
        5: 0.0,
        6: 185.0,
        7: 200.0,
        8: 200.0,
        9: 200.0,
        10: 200.0,
    }
    peaks: dict[int, float | None] = {}
    for cap, exits in expected_exits.items():
        sim = run_discrete_simulation(
            _g5_graph(),
            60.0,
            AVAIL,
            _cfg(wip_cap_mode="conwip", wip_cap_units=float(cap)),
        )
        assert sim.flow_boundaries["manufacturing"].exits_count == pytest.approx(
            exits, abs=1e-6
        ), f"上限 {cap} 的合格离界数被改变"
        peaks[cap] = sim.conwip_active_max_units

    assert peaks[9] == pytest.approx(8.5, abs=1e-9)
    assert peaks[10] == pytest.approx(8.5, abs=1e-9)


# ---------- A5：P1-06 零 CT 必须拒绝，报废 100% / 良率 0 必须真实零产出 ----------


def test_p1_06_zero_ct_rejected_and_extreme_scrap_yields_zero_good_output(client: TestClient):
    """零 CT：引擎抛 ValueError，REST 同步 / 异步 / 扫描端点返回 400。

    报废率 100% 或良率 0：静态 r_b 与仿真合格产出都必须是 0。
    审计实测（整改前）：cycleTimeSec=0 → 仿真 201、avg_daily_throughput = 100.0；
    scrapRatePct=100 → 5.0（静态 r_b 80.0）；yieldPct=0 → 1.5（静态 r_b 0.8）。
    """
    zero_ct_graph = _serial_line([0.0])
    with pytest.raises(ValueError):
        run_discrete_simulation(zero_ct_graph, 50.0, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0))

    pid = client.get("/api/projects").json()[0]["id"]
    created = client.post(
        f"/api/projects/{pid}/alternatives",
        json={
            "name": "audit-zero-ct",
            "graph": zero_ct_graph.model_dump(),
            "customer_demand_per_day": 50.0,
            "available_time_sec_per_day": AVAIL,
        },
    )
    assert created.status_code == 201, created.text
    alt_id = created.json()["id"]
    cfg_json = _cfg(sim_days=3.0, warmup_days=1.0).model_dump()

    assert client.post(f"/api/alternatives/{alt_id}/simulate", json=cfg_json).status_code == 400
    assert (
        client.post(f"/api/alternatives/{alt_id}/simulate/async", json=cfg_json).status_code == 400
    )
    assert (
        client.post(
            f"/api/alternatives/{alt_id}/wip-sweep/jobs",
            json={"sim_config": cfg_json, "wip_points": [3]},
        ).status_code
        == 400
    )

    for node_kwargs in ({"scrapRatePct": 100}, {"yieldPct": 0}):
        graph = _set_node(_serial_line([360.0]), "p1", **node_kwargs)
        diag = compute_flow_diagnostics(graph, 50.0, AVAIL)
        assert diag.core.rb_per_day == pytest.approx(0.0, abs=1e-9)

        sim = run_discrete_simulation(graph, 50.0, AVAIL, _cfg(sim_days=3.0, warmup_days=1.0))
        assert sim.flow_boundaries["manufacturing"].exits_count == pytest.approx(0.0, abs=1e-9)
        assert sim.total_completed_units == pytest.approx(0.0, abs=1e-9)


# ---------- A1：P2-02 单次复制不得给出 0 宽度置信区间 ----------


def test_p2_02_single_replication_ci_is_none():
    """审计实测（整改前）：_ci95_halfwidth([1]) = 0.0（应为空）。

    参考值：_ci95_halfwidth([10, 12, 14]) = 4.96867641664592。
    """
    assert _ci95_halfwidth([]) is None
    assert _ci95_halfwidth([1.0]) is None
    assert _ci95_halfwidth([10.0, 12.0, 14.0]) == pytest.approx(4.96867641664592, rel=1e-9)

    single = run_wip_sweep_experiment(
        graph=_serial_line([240.0, 260.0, 280.0]),
        customer_demand_per_day=90.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(),
        wip_points=[1, 2, 4, 7],
    )
    for point in single.points:
        assert point.th_ci95 is None
        assert point.ct_ci95_days is None
        assert point.th_mean is not None

    multi = run_wip_sweep_experiment(
        graph=_serial_line([240.0, 260.0, 280.0]),
        customer_demand_per_day=90.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(ct_cv=0.35, replications=3),
        wip_points=[1, 2, 4, 7],
    )
    assert all(p.th_ci95 is not None for p in multi.points)
    assert any(p.ct_ci95_days is not None for p in multi.points)
    for point in multi.points:
        if point.ct_ci95_days is not None:
            assert point.ct_ci95_days > 0


# ---------- B1：P1-04 建议子段必须经闭环复核且复核结果非 restricted ----------


def _subrange_diag(graph: VsmGraph, demand: float, start: str, end: str):
    return compute_flow_diagnostics(
        graph,
        demand,
        AVAIL,
        boundary="custom_range",
        subrange_start_id=start,
        subrange_end_id=end,
    )


def test_p1_04_suggested_subrange_is_verified_non_restricted():
    """受限拓扑给出的建议子段，切换后必须真的可用；无可用子段时不得给出建议。

    审计实测（整改前）：G5 建议 p-asm→p-label，复核仍为 restricted 且 0 条曲线（死循环）；
    共享超载工人池图建议 p1→p2、返工环图建议 p2→p3，复核同样仍为 restricted。
    """
    g5 = _g5_graph()
    diag = compute_flow_diagnostics(g5, 200.0, AVAIL)
    assert diag.applicability.level == "restricted"
    suggestion = diag.applicability.suggested_subrange
    assert suggestion is not None and len(suggestion) == 2
    sub = _subrange_diag(g5, 200.0, suggestion[0], suggestion[1])
    assert sub.applicability.level != "restricted"
    assert len(sub.curves) > 0
    # 复核通过的子段不得再给出建议（否则「点完仍受限、同一按钮再次出现」）
    assert sub.applicability.suggested_subrange is None

    # 共享超载工人池：不存在可用子段 → 不给建议（前端不显示按钮）
    pool = _make_worker_pool_graph(1, 80)
    pool_diag = compute_flow_diagnostics(pool, 800.0, AVAIL)
    assert pool_diag.applicability.level == "restricted"
    assert pool_diag.applicability.suggested_subrange is None

    # 返工环：环上节点不得进入建议子段
    loop = _add(_serial_line([60.0, 90.0, 120.0, 80.0]), [], [_edge("loop", "p3", "p2")])
    loop_diag = compute_flow_diagnostics(loop, 80.0, AVAIL)
    assert loop_diag.applicability.level == "restricted"
    assert loop_diag.applicability.suggested_subrange is None

    # 分支不对称：既有有效建议必须保留，且复核通过
    asym = _add(
        _serial_line([60.0, 90.0, 120.0, 80.0]),
        [_process("side", 500.0)],
        [_edge("a", "p1", "side"), _edge("b", "side", "cust")],
    )
    asym_diag = compute_flow_diagnostics(asym, 80.0, AVAIL)
    assert asym_diag.applicability.level == "restricted"
    asym_suggestion = asym_diag.applicability.suggested_subrange
    assert asym_suggestion == ["p2", "p4"]
    asym_sub = _subrange_diag(asym, 80.0, asym_suggestion[0], asym_suggestion[1])
    assert asym_sub.applicability.level != "restricted"
    assert len(asym_sub.curves) > 0


# ---------- B2：P1-07 利特尔残差 ≤ 5% 不得再判为 inconsistent ----------


def test_p1_07_littles_law_low_error_never_inconsistent():
    """首站报废 55%、需求 80、上限 2：守恒 balanced、利特尔差 0.57%、窗口在制品 1.0 → 2.0。

    审计实测（整改前）：报 inconsistent（公式残差 0.57% 却因「漂移 > 阈值」被误判）。
    """
    graph = _set_node(_serial_line([180.0, 360.0]), "p1", scrapRatePct=55)
    sim = run_discrete_simulation(
        graph,
        80.0,
        AVAIL,
        _cfg(wip_cap_mode="conwip", wip_cap_units=2.0),
    )
    diag = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=sim)

    assert diag.flow_balance.status == "balanced"
    assert diag.littles_law.relative_error_pct == pytest.approx(0.57, abs=0.05)
    assert diag.littles_law.wip_window_start == pytest.approx(1.0, abs=1e-6)
    assert diag.littles_law.wip_window_end == pytest.approx(2.0, abs=1e-6)
    # 残差 ≤ 5% 且绝对变化 ≤ 1.5 件（小在制品量下的整数离散波动）→ consistent
    assert diag.littles_law.status == "consistent"
    assert diag.littles_law.status != "inconsistent"


# ---------- B3：P1-08 有效秒表样本优先 + 无效样本过滤统一 ----------


def test_p1_08_stopwatch_cv0_priority_and_invalid_sample_filtering():
    """有效秒表样本优先于节点手工值；非正数 / 非有限样本先过滤，过滤后 ≥ 3 条即生效。

    审计实测（整改前）：混合 [-1, 0, 10, 20, 30] 落到 node_config 0.31（应为 stopwatch_samples 0.50）。
    """
    cases: list[tuple[list[float] | None, float | None, float, str, int | None]] = [
        (None, 0.31, 0.31, "node_config", None),
        ([], 0.31, 0.31, "node_config", None),
        ([0, -2], 0.31, 0.31, "node_config", None),
        ([1], 0.31, 0.31, "node_config", None),
        ([1, 2], 0.31, 0.31, "node_config", None),
        ([10, 20, 30], 0.31, 0.5, "stopwatch_samples", 3),
        ([-1, 0, 10, 20, 30], 0.31, 0.5, "stopwatch_samples", 3),
        (None, None, 0.1, "global_default", None),
    ]
    for samples, manual, cv0, source, count in cases:
        graph = _serial_line([360.0])
        if samples is not None:
            _set_node(graph, "p1", fieldCtSamplesSec=samples)
        if manual is not None:
            _set_node(graph, "p1", processCtCv=manual)
        row = compute_flow_diagnostics(
            graph, 50.0, AVAIL, simulation_config=SimulationConfigIn(ct_cv=0.14)
        ).process_variability[0]
        assert row.cv0_source == source, (samples, manual, row.cv0_source)
        assert row.cv0 == pytest.approx(cv0, abs=1e-9), (samples, manual, row.cv0)
        assert row.cv0_sample_count == count, (samples, manual, row.cv0_sample_count)


# ---------- B4：P1-09 跨入口严格整数校验 ----------


def _create_alt(client: TestClient, graph: VsmGraph, demand: float, name: str) -> str:
    pid = client.get("/api/projects").json()[0]["id"]
    created = client.post(
        f"/api/projects/{pid}/alternatives",
        json={
            "name": name,
            "graph": graph.model_dump(),
            "customer_demand_per_day": demand,
            "available_time_sec_per_day": AVAIL,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _mcp_call(tool: str, arguments: dict) -> dict:
    resp = handle_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
    )
    assert resp is not None
    return resp["result"]


def test_p1_09_strict_int_validation_consistent_across_rest_mcp_engine(client: TestClient):
    """[true] / ["3"] / [3.0] / [3.5] 在引擎、REST、MCP 三个入口必须一致拒绝。

    审计实测（整改前）：REST 与 MCP 把 true→1、"3"→3、3.0→3 隐式转换后放行。
    """
    bad_points: list[list[object]] = [[True], ["3"], [3.0], [3.5]]
    graph = _serial_line([360.0])

    # 引擎直接调用
    for bad in bad_points:
        with pytest.raises(ValueError):
            run_wip_sweep_experiment(
                graph=graph,
                customer_demand_per_day=80.0,
                available_time_sec_per_day=AVAIL,
                config=_cfg(),
                wip_points=bad,  # type: ignore[arg-type]
            )

    alt_id = _create_alt(client, graph, 80.0, "audit-strict-int")
    cfg_json = _cfg().model_dump()

    # REST：422
    for bad in bad_points:
        resp = client.post(
            f"/api/alternatives/{alt_id}/wip-sweep/jobs",
            json={"sim_config": cfg_json, "wip_points": bad},
        )
        assert resp.status_code == 422, (bad, resp.status_code, resp.text)

    # MCP：结构化错误（isError=true）
    for bad in bad_points:
        result = _mcp_call(
            "run_wip_sweep_experiment",
            {"alternative_id": alt_id, "sim_config": cfg_json, "wip_points": bad},
        )
        assert result["isError"] is True, (bad, result)
        assert "参数校验失败" in result["content"][0]["text"]

    # 一键建方案的推荐上限与仿真配置整数字段同样拒绝布尔 / 字符串 / 小数
    for bad_cap in (True, "3", 3.0, 3.5):
        with pytest.raises(ValidationError):
            WipSweepApplyRequest(name="audit", recommended_wip_cap=bad_cap)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        _cfg(replications=True)
    with pytest.raises(ValidationError):
        _cfg(base_seed=True)


# ---------- B5：P2-01 口径提示不得暴露程序字段名与符号 ----------


def test_p2_01_sweep_notes_contain_no_raw_field_names():
    """扫描结果的口径提示必须是业务中文表述：notes 不得出现程序字段名与 W_0 / r_b 符号。

    审计实测（整改前）：notes 原样渲染 avg_wip_observed / service_level_pct /
    final_delivery_rate_pct / proc_unit_factor。

    推荐原因（reason）同样不得出现程序字段名；但业务符号 `r_b` 仍保留 —— 面板快照条
    仍以 `W₀ / r_b` 展示同一口径，且既有 golden 用例
    `test_t32_sweep_reports_unachievable_when_demand_exceeds_rb` 断言 reason 含 `r_b`，
    按「不修改既有断言」的红线保留该符号，只在 notes 侧去符号化。
    """
    banned_fields = (
        "avg_wip_observed",
        "service_level_pct",
        "final_delivery_rate_pct",
        "final_delivery_rate_cohort_pct",
        "proc_unit_factor",
        "th_mean",
        "ct_mean_days",
        "wip_cap_low",
        "wip_cap_high",
        "sustained_capacity_warning",
        "backorder_cohort_insufficient",
    )
    banned_symbols = ("W_0", "r_b")
    results = [
        run_wip_sweep_experiment(
            graph=_serial_line([360.0]),
            customer_demand_per_day=80.0,
            available_time_sec_per_day=AVAIL,
            config=_cfg(),
            wip_points=[2, 4],
        ),
        run_wip_sweep_experiment(
            graph=_with_fg_stock(_g5_graph(), 600.0),
            customer_demand_per_day=60.0,
            available_time_sec_per_day=AVAIL,
            config=_cfg(),
            wip_points=[3, 4, 5, 6],
            target_service_level_pct=95.0,
        ),
    ]
    for res in results:
        for text in res.notes:
            for name in (*banned_fields, *banned_symbols):
                assert name not in text, (name, text)
        reason = res.recommendation.reason or ""
        for name in banned_fields:
            assert name not in reason, (name, reason)

    notes = results[0].notes
    assert any("理想临界在制品" in note for note in notes)
    assert any("即时满足率" in note for note in notes)
    assert any("瓶颈有效产能上限" in note for note in notes)


# ---------- B5：P2-03 待处理扫描作业上限返回 429 ----------


def test_p2_03_wip_sweep_pending_queue_cap_returns_429(client: TestClient, monkeypatch):
    """待处理（pending / running）扫描作业达到上限时返回 429，且被拒绝的作业不得入队。"""
    alt_id = _create_alt(client, _serial_line([360.0]), 80.0, "audit-queue-cap")
    cfg_json = _cfg().model_dump()

    fake_jobs = {
        f"fake-{i}": {"job_id": f"fake-{i}", "status": "pending", "created_at": 0.0}
        for i in range(backend_routes.WIP_SWEEP_MAX_PENDING)
    }
    monkeypatch.setattr(backend_routes, "_WIP_SWEEP_JOBS", fake_jobs)

    resp = client.post(
        f"/api/alternatives/{alt_id}/wip-sweep/jobs",
        json={"sim_config": cfg_json, "wip_points": [2]},
    )
    assert resp.status_code == 429, resp.text
    assert "排队已满" in resp.json()["detail"]
    assert len(fake_jobs) == backend_routes.WIP_SWEEP_MAX_PENDING

    # 已完结作业不占排队名额
    for job in fake_jobs.values():
        job["status"] = "completed"
    ok = client.post(
        f"/api/alternatives/{alt_id}/wip-sweep/jobs",
        json={"sim_config": cfg_json, "wip_points": [2]},
    )
    assert ok.status_code == 202, ok.text


# ---------- B5：P2-04 MCP include_curves 不得隐式绕过受限门禁 ----------


def test_p2_04_mcp_include_curves_respects_restricted_gate_unless_forced(client: TestClient):
    """include_curves 只控制序列化；受限拓扑下必须显式 force_curves 才输出曲线。"""
    alt_id = _create_alt(client, _g5_graph(), 200.0, "audit-mcp-curves")

    def payload(args: dict) -> dict:
        result = _mcp_call("diagnose_flow_physics", {"alternative_id": alt_id, **args})
        assert result["isError"] is False, result
        return json.loads(result["content"][0]["text"])

    gated = payload({"include_curves": True})
    assert gated["applicability"]["level"] == "restricted"
    assert gated["curves"] == []

    forced = payload({"include_curves": True, "force_curves": True})
    assert forced["applicability"]["level"] == "restricted"
    assert len(forced["curves"]) > 0

    hidden = payload({"include_curves": False, "force_curves": True})
    assert hidden["curves"] == []


# ---------- 历史旧 JSON（缺 Batch A / B 新增字段）兼容回归 ----------


def test_legacy_json_without_batch_ab_fields_loads_and_diagnoses():
    """缺 Batch A / B 新增字段的历史仿真 JSON 必须能加载并参与流动诊断，不得抛错。

    新增字段全部为可选（默认 None / False），加载后保持缺省；扫描层据此回退到展示字段。
    """
    graph = _serial_line([360.0, 360.0])
    sim = run_discrete_simulation(graph, 80.0, AVAIL, _cfg())
    raw = json.loads(sim.model_dump_json())

    top_level_fields = (
        # Batch A
        "backorder_created_total",
        "backorder_fulfilled_total",
        "backorder_cohort_demand_total",
        "backorder_cohort_delivered_total",
        "fg_wip_window_start",
        "fg_wip_window_end",
        "fg_net_drawdown_units",
        "sustained_capacity_warning",
        # Batch B
        "demand_events_total",
        "fulfilled_demand_total",
        "on_time_events_total",
    )
    replication_fields = (
        # Batch A：单次复制的制造边界口径
        "mfg_throughput_per_day",
        "mfg_avg_ct_days",
        "mfg_p95_ct_days",
        "mfg_ct_sample_count",
        "mfg_lead_time_basis",
    )
    missing = [key for key in top_level_fields if key not in raw]
    assert not missing, missing
    assert raw["replication_summaries"], "最新结果应含复制摘要"
    for rep in raw["replication_summaries"]:
        missing_rep = [key for key in replication_fields if key not in rep]
        assert not missing_rep, missing_rep

    legacy_raw = {key: value for key, value in raw.items() if key not in top_level_fields}
    legacy_raw["replication_summaries"] = [
        {key: value for key, value in rep.items() if key not in replication_fields}
        for rep in raw["replication_summaries"]
    ]

    loaded = backend_routes._load_stored_sim_result(legacy_raw)
    assert loaded.demand_events_total is None
    assert loaded.fulfilled_demand_total is None
    assert loaded.on_time_events_total is None
    assert loaded.backorder_created_total is None
    assert loaded.sustained_capacity_warning is False
    assert loaded.replication_summaries[0].mfg_throughput_per_day is None
    assert loaded.replication_summaries[0].mfg_ct_sample_count == 0

    diag = compute_flow_diagnostics(graph, 80.0, AVAIL, simulation=loaded)
    assert diag.core.rb_per_day > 0
    assert diag.littles_law.status != ""
    assert diag.applicability.level in {"high", "reference", "restricted"}


# ---------- C1：R2-01 逐点实际可持续供给护栏 + 零产能兜底 ----------


def test_r2_01_per_point_sustainable_supply_blocks_conwip_throttled_fg_drawdown():
    """五站 360 s + 期初成品 600 + 需求 60 + 目标 95%（目标所需供给 57 件/天）。

    二审实测（整改前）：上限 1/2/3 的制造吞吐只有 16/32/48 件/天，靠成品净消耗 176/112/48 件
    把即时满足率撑到 100%，仍被推荐为下限 1、上限 2；零产能（良率 0 / 报废 100%）也放行。
    """
    graph = _with_fg_stock(_serial_line([360.0] * 5), 600.0)
    res = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=60.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(),
        wip_points=[1, 2, 3, 4, 5],
        target_service_level_pct=95.0,
    )
    by_cap = {p.wip_cap: p for p in res.points}
    assert [round(by_cap[cap].th_mean, 6) for cap in (1, 2, 3, 4, 5)] == [
        16.0,
        32.0,
        48.0,
        64.0,
        80.0,
    ]

    for cap in (1, 2, 3):
        point = by_cap[cap]
        assert point.service_level_pct == 100.0  # 短期交付看似达标
        assert point.fg_net_drawdown_units is not None and point.fg_net_drawdown_units > 0
        assert point.sustained_capacity_warning is True
        assert point.meets_targets is False
        assert "目标所需供给" in (point.reject_reason or "")

    for cap in (4, 5):
        assert by_cap[cap].meets_targets is True
        assert by_cap[cap].reject_reason is None
        assert by_cap[cap].sustained_capacity_warning is False

    rec = res.recommendation
    assert rec.target_achievable is True
    assert rec.wip_cap_low == 4
    assert rec.wip_cap_high == 5

    # 零产能兜底：良率 0 / 报废 100%，单站、首站、末站共六种组合都不得给出任何正目标推荐
    for quality in ({"scrapRatePct": 100}, {"yieldPct": 0}):
        for cts, nid in (([360.0], "p1"), ([180.0, 360.0], "p1"), ([360.0, 180.0], "p2")):
            zero_graph = _with_fg_stock(_set_node(_serial_line(cts), nid, **quality), 600.0)
            zero = run_wip_sweep_experiment(
                graph=zero_graph,
                customer_demand_per_day=60.0,
                available_time_sec_per_day=AVAIL,
                config=_cfg(),
                wip_points=[1, 2, 3],
                target_service_level_pct=99.0,
            )
            assert zero.rb_per_day == pytest.approx(0.0, abs=1e-9), (quality, cts, nid)
            assert zero.recommendation.target_achievable is False, (quality, cts, nid)
            assert zero.recommendation.wip_cap_low is None
            assert zero.recommendation.wip_cap_high is None
            for point in zero.points:
                assert point.th_mean == pytest.approx(0.0, abs=1e-9)
                assert point.meets_targets is False

    # 报废 90%（3 次复制）：实产约 9.42 件/天，远低于目标所需供给 59.40 件/天
    scrap_graph = _with_fg_stock(_set_node(_serial_line([360.0]), "p1", scrapRatePct=90), 600.0)
    scrap = run_wip_sweep_experiment(
        graph=scrap_graph,
        customer_demand_per_day=60.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(replications=3),
        wip_points=[1, 2, 3],
        target_service_level_pct=99.0,
    )
    assert scrap.recommendation.target_achievable is False
    for point in scrap.points:
        assert point.th_mean < 60.0 * 0.99
        assert point.meets_targets is False

    # 反向对照：不得简单排除所有库存下降点——吞吐已达目标所需供给（80 ≥ 60）时正常通过
    control = run_wip_sweep_experiment(
        graph=_with_fg_stock(_serial_line([360.0]), 600.0),
        customer_demand_per_day=120.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(),
        wip_points=[1, 2],
        target_service_level_pct=50.0,
    )
    assert control.recommendation.target_achievable is True
    assert control.recommendation.wip_cap_low == 1
    for point in control.points:
        assert point.fg_net_drawdown_units is not None and point.fg_net_drawdown_units > 0
        assert point.meets_targets is True


# ---------- C2：R2-02 后端统一 meets_targets / reject_reason ----------


def test_r2_02_point_meets_targets_and_reject_reason_single_source_of_truth(monkeypatch):
    """23749/25000 = 94.996%（展示 95.00%）必须判未达标，23750/25000 = 95.000% 才达标。

    二审实测（整改前）：后端按原始计数拒绝，前端用舍入后的百分数重算，两行都显示「达标」。
    """
    graph = _serial_line([180.0])
    base = run_discrete_simulation(graph, 80.0, AVAIL, _cfg())

    def fake(count: int):
        return base.model_copy(
            update={
                "demand_events_total": 25000,
                "fulfilled_demand_total": count,
                "on_time_events_total": count,
                "service_level_pct": 95.0,
                "on_time_delivery_pct": 95.0,
            }
        )

    results = {}
    for count in (23749, 23750):
        monkeypatch.setattr(
            phy, "run_discrete_simulation", lambda *a, _count=count, **k: fake(_count)
        )
        results[count] = run_wip_sweep_experiment(
            graph=graph,
            customer_demand_per_day=80.0,
            available_time_sec_per_day=AVAIL,
            config=_cfg(),
            wip_points=[2],
            target_service_level_pct=95.0,
        )

    below = results[23749].points[0]
    assert below.service_level_pct == 95.0  # 展示值看似达标
    assert below.meets_targets is False
    reason = below.reject_reason or ""
    assert "94.996%" in reason
    assert "23749/25000" in reason
    assert "四舍五入" in reason
    assert results[23749].recommendation.target_achievable is False

    exact = results[23750].points[0]
    assert exact.meets_targets is True
    assert exact.reject_reason is None
    assert results[23750].recommendation.target_achievable is True
    assert results[23750].recommendation.wip_cap_low == 2


# ---------- C3：R2-03 利特尔精确 5% 浮点边界 ----------


def test_r2_03_littles_law_exact_5pct_float_boundary():
    """十进制恰 5% 在二进制下算成 5.000000000000004%，必须仍判一致；真超阈仍判不一致。"""
    balance = SimpleNamespace(status="balanced")

    for wip, ct in ((1, 1.05), (2, 2.1), (4, 4.2), (8, 8.4), (10, 10.5)):
        out = _check_littles_law(
            "simulation",
            "observed",
            True,
            balance,
            1.0,
            ct,
            wip,
            wip,
            wip,
            100.0,
            100.0,
            0.0,
            1.0,
        )
        assert out.status == "consistent", (wip, ct, out.status)
        assert out.relative_error_pct == 5.0

    over = _check_littles_law(
        "simulation",
        "observed",
        True,
        balance,
        1.0,
        1.0500000333,
        1,
        1,
        1,
        100.0,
        100.0,
        0.0,
        1.0,
    )
    assert over.status == "inconsistent"


# ---------- C4：R2-04 韧性与仿真内核布尔值全入口拒绝 ----------


def test_r2_04_resilience_and_direct_sim_reject_bool_ints(client: TestClient):
    """replications=true / base_seed=false 在韧性 REST、策略对比、MCP 与内核直调都必须拒绝。

    二审实测（整改前）：普通仿真 / 异步仿真 / 扫描为 422，韧性分析返回 201、策略对比返回 200；
    用 model_copy(update=...) 绕过校验直接调 DES 也能跑。
    """
    graph = _serial_line([360.0])
    alt_id = _create_alt(client, graph, 80.0, "audit-r2-04")
    payload = {
        "name": "r2-04",
        "sim_days": 5.0,
        "warmup_days": 1.0,
        "replications": 1,
        "base_seed": 83,
        "ct_cv": 0.0,
        "disruption": {
            "disruption_type": "supplier_outage",
            "target_node_id": "sup",
            "start_day": 3.0,
            "duration_days": 1.0,
            "severity": 1.0,
        },
    }

    for bad in ({"replications": True}, {"base_seed": False}):
        resp = client.post(f"/api/alternatives/{alt_id}/resilience", json={**payload, **bad})
        assert resp.status_code == 422, (bad, resp.status_code, resp.text)
        cmp_resp = client.post(
            f"/api/alternatives/{alt_id}/resilience/compare-strategies", json={**payload, **bad}
        )
        assert cmp_resp.status_code == 422, (bad, cmp_resp.status_code, cmp_resp.text)
        mcp = _mcp_call(
            "run_resilience_analysis", {"alternative_id": alt_id, **payload, **bad}
        )
        assert mcp["isError"] is True, (bad, mcp)
        assert "参数校验失败" in mcp["content"][0]["text"]

    # 内核入口：绕过 Pydantic（model_copy）直接传入布尔值也必须抛 ValueError
    cfg = _cfg()
    with pytest.raises(ValueError):
        run_discrete_simulation(graph, 80.0, AVAIL, cfg.model_copy(update={"replications": True}))
    with pytest.raises(ValueError):
        validate_sim_inputs(graph, cfg.model_copy(update={"base_seed": False}))

    request = ResilienceRequest(
        name="r2-04",
        disruption=DisruptionSpec(target_node_id="sup", start_day=3.0, duration_days=1.0),
        sim_days=5.0,
        warmup_days=1.0,
        replications=1,
        base_seed=83,
        ct_cv=0.0,
        enable_breakdowns=False,
    )
    with pytest.raises(ValueError):
        run_resilience_analysis(
            graph=graph,
            customer_demand_per_day=80.0,
            available_time_sec_per_day=AVAIL,
            request=request.model_copy(update={"replications": True}),
        )


# ---------- C5：R2-05 低目标欠交门槛失败原因优先级 ----------


def test_r2_05_low_target_backorder_threshold_failure_reports_clear_rate_reason():
    """需求 100、产能 80、即时目标 0、宽限 3 天、补交目标 70%，实测欠交完成率 80%。

    二审实测（整改前）：门槛 80% 推荐 2，门槛 81% 正确拒绝却只提示产能不足。
    """
    graph = _serial_line([360.0])

    def sweep(rate: float):
        return run_wip_sweep_experiment(
            graph=graph,
            customer_demand_per_day=100.0,
            available_time_sec_per_day=AVAIL,
            config=_cfg(),
            wip_points=[2],
            target_service_level_pct=0.0,
            target_final_delivery_rate_pct=70.0,
            backorder_grace_days=3.0,
            min_backorder_clear_rate_pct=rate,
        )

    ok = sweep(80.0)
    assert ok.recommendation.target_achievable is True
    assert ok.recommendation.wip_cap_low == 2
    assert ok.points[0].meets_targets is True

    failed = sweep(81.0)
    assert failed.recommendation.target_achievable is False
    reason = failed.recommendation.reason or ""
    assert reason.startswith("所有扫描点")
    assert "欠交完成率" in reason
    assert "81%" in reason
    # 产能不足只能作为背景附注，不得掩盖真正未通过的门槛
    assert "主因是欠交完成率不足" in reason

    point = failed.points[0]
    assert point.backorder_incomplete is True
    assert point.meets_targets is False
    assert "欠交完成率" in (point.reject_reason or "")


# ---------- C6：R2-06 强制外推警告 + CT 样本来源透明化 ----------


def test_r2_06_forced_restricted_curves_explicit_warning_and_ct_sample_scope(client: TestClient):
    """G5 受限拓扑 force_curves=True 必须专门说明本次是强制外推；全报废扫描点标明样本来源。"""
    g5 = _g5_graph()
    gated = compute_flow_diagnostics(g5, 200.0, AVAIL)
    assert gated.applicability.level == "restricted"
    assert gated.curves == []
    assert gated.applicability.forced_extrapolation is False
    assert gated.applicability.forced_warning is None

    forced = compute_flow_diagnostics(g5, 200.0, AVAIL, force_curves=True)
    assert forced.applicability.level == "restricted"
    assert len(forced.curves) > 0
    assert forced.applicability.forced_extrapolation is True
    assert "强制外推" in (forced.applicability.forced_warning or "")

    # MCP 原样透出
    alt_id = _create_alt(client, g5, 200.0, "audit-r2-06")
    result = _mcp_call(
        "diagnose_flow_physics",
        {"alternative_id": alt_id, "include_curves": True, "force_curves": True},
    )
    assert result["isError"] is False, result
    payload = json.loads(result["content"][0]["text"])
    assert payload["applicability"]["forced_extrapolation"] is True
    assert "强制外推" in (payload["applicability"]["forced_warning"] or "")

    # 正常扫描点：合格离界样本
    normal = run_wip_sweep_experiment(
        graph=_serial_line([360.0]),
        customer_demand_per_day=80.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(),
        wip_points=[2],
    )
    assert normal.points[0].ct_sample_scope == "good_only"

    # 全报废：无合格样本，CT 回退全部离界样本（含报废件），必须标明来源
    scrap_graph = _with_fg_stock(_set_node(_serial_line([360.0]), "p1", scrapRatePct=100), 600.0)
    scrap = run_wip_sweep_experiment(
        graph=scrap_graph,
        customer_demand_per_day=60.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(),
        wip_points=[2],
        target_service_level_pct=0.0,
    )
    point = scrap.points[0]
    assert point.th_mean == pytest.approx(0.0, abs=1e-9)
    assert point.ct_sample_scope == "all_exits_fallback"


# ---------- Batch D3（2026-12-28）：#32 顶层节拍读客户节点班次日历 ----------


def test_d3_32_takt_uses_customer_node_shift_calendar():
    """客户节点绑定班次日历后，顶层客户节拍按该日历的日有效工时计算。

    复现 #32：客户节点绑定「双班制」净可用 55,200 秒/天、日需求 920、方案默认 28,800 →
    顶层节拍应为 60.0 秒/件（整改前按方案默认工时算得 31.30）。方案默认工时的输出与
    未绑定日历的节点口径保持不变。
    """
    graph = _set_node(
        _serial_line([360.0]),
        "cust",
        shiftCalendarId="cal-double",
        dailyDemand=920.0,
    )
    kpis = calculate_vsm_kpis(
        graph=graph,
        customer_demand_per_day=920.0,
        available_time_sec_per_day=28800.0,
        shift_calendars={"cal-double": 55200.0},
    )

    assert kpis.takt_time_sec == pytest.approx(60.0, abs=1e-6)
    assert kpis.takt_available_sec_per_day == pytest.approx(55200.0, abs=1e-6)
    assert kpis.takt_basis == "customer_calendar"
    # 方案默认工时仍原样输出（节点节拍回退、需求传递与产能仍按方案默认）
    assert kpis.available_time_sec_per_day == pytest.approx(28800.0, abs=1e-6)
    codes = {w.code for w in kpis.warnings}
    assert "takt_basis_customer_calendar" in codes


def test_d3_32_takt_falls_back_to_alternative_default_when_unbound():
    """客户节点未绑定日历（或日历不存在）时，顶层节拍必须回退方案默认工时。

    这是保证既有 golden 断言零影响的关键：未绑定时行为与整改前完全一致。
    """
    graph = _set_node(_serial_line([360.0]), "cust", dailyDemand=920.0)
    kpis = calculate_vsm_kpis(
        graph=graph,
        customer_demand_per_day=920.0,
        available_time_sec_per_day=28800.0,
        shift_calendars={"cal-double": 55200.0},
    )

    assert kpis.takt_basis == "alternative_default"
    assert kpis.takt_available_sec_per_day == pytest.approx(28800.0, abs=1e-6)
    assert kpis.takt_time_sec == pytest.approx(28800.0 / 920.0, abs=0.005)
    assert not any(w.code.startswith("takt_basis_") for w in kpis.warnings)

    # 绑定了不存在的日历 ID 同样回退
    missing = _set_node(_serial_line([360.0]), "cust", shiftCalendarId="cal-gone")
    kpis_missing = calculate_vsm_kpis(
        graph=missing,
        customer_demand_per_day=920.0,
        available_time_sec_per_day=28800.0,
        shift_calendars={"cal-double": 55200.0},
    )
    assert kpis_missing.takt_basis == "alternative_default"
    assert kpis_missing.takt_time_sec == pytest.approx(28800.0 / 920.0, abs=0.005)


def test_d3_32_multiple_customer_calendars_weighted_by_demand():
    """多个客户节点绑定不同日历时按各自日需求加权平均，并给出混合口径警告。"""
    graph = _add(_serial_line([360.0]), [_customer("cust2", 300.0)], [])
    _set_node(graph, "cust", shiftCalendarId="cal-double", dailyDemand=600.0)
    _set_node(graph, "cust2", shiftCalendarId="cal-single")

    kpis = calculate_vsm_kpis(
        graph=graph,
        customer_demand_per_day=900.0,
        available_time_sec_per_day=28800.0,
        shift_calendars={"cal-double": 55200.0, "cal-single": 28800.0},
    )

    expected_avail = (55200.0 * 600.0 + 28800.0 * 300.0) / 900.0  # 46,400 秒/天
    assert kpis.takt_basis == "customer_calendar_weighted"
    assert kpis.takt_available_sec_per_day == pytest.approx(expected_avail, abs=1e-2)
    assert kpis.takt_time_sec == pytest.approx(expected_avail / 900.0, abs=0.01)
    codes = {w.code for w in kpis.warnings}
    assert "takt_basis_customer_calendar_mixed" in codes
    assert "takt_basis_customer_calendar" in codes


# ---------- Batch D3（2026-12-28）：#34 项目默认工时同步 ----------


def test_d3_34_project_default_avail_not_synced_by_default(client: TestClient):
    """默认不勾选同步：改项目默认工时不得影响已有方案（#34 的既有行为保持可控）。"""
    proj = client.post(
        "/api/projects",
        json={
            "name": "D3-34 不同步",
            "customer_demand_per_day": 400.0,
            "available_time_sec_per_day": 28800.0,
        },
    ).json()
    proj_id = proj["id"]
    alt2 = client.post(
        f"/api/projects/{proj_id}/alternatives",
        json={
            "name": "方案二",
            "customer_demand_per_day": 450.0,
            "available_time_sec_per_day": 28800.0,
        },
    )
    assert alt2.status_code == 201, alt2.text

    resp = client.put(f"/api/projects/{proj_id}", json={"available_time_sec_per_day": 56520.0})
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["available_time_sec_per_day"] == pytest.approx(56520.0)
    assert len(body["alternatives"]) == 2
    assert all(
        a["available_time_sec_per_day"] == pytest.approx(28800.0) for a in body["alternatives"]
    )


def test_d3_34_sync_alternatives_updates_avail_only(client: TestClient):
    """勾选 sync_alternatives：项目下所有方案的日有效工时一并更新，日客户需求不动。"""
    proj = client.post(
        "/api/projects",
        json={
            "name": "D3-34 同步",
            "customer_demand_per_day": 400.0,
            "available_time_sec_per_day": 28800.0,
        },
    ).json()
    proj_id = proj["id"]
    alt2 = client.post(
        f"/api/projects/{proj_id}/alternatives",
        json={
            "name": "方案二",
            "customer_demand_per_day": 450.0,
            "available_time_sec_per_day": 25200.0,
        },
    )
    assert alt2.status_code == 201, alt2.text

    resp = client.put(
        f"/api/projects/{proj_id}",
        json={"available_time_sec_per_day": 56520.0, "sync_alternatives": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["available_time_sec_per_day"] == pytest.approx(56520.0)
    assert "sync_alternatives" not in body
    assert len(body["alternatives"]) == 2
    assert all(
        a["available_time_sec_per_day"] == pytest.approx(56520.0) for a in body["alternatives"]
    )
    # 只同步工时，不动各方案的日客户需求
    demands = sorted(a["customer_demand_per_day"] for a in body["alternatives"])
    assert demands[0] == pytest.approx(400.0)
    assert demands[1] == pytest.approx(450.0)

    # 重新读取确认已落库
    fetched = client.get(f"/api/projects/{proj_id}").json()
    assert all(
        a["available_time_sec_per_day"] == pytest.approx(56520.0)
        for a in fetched["alternatives"]
    )


# ---------- Batch D5：#35 产品族编辑（PUT /products/{id}） ----------


def _d5_setup(client: TestClient) -> dict:
    """建项目 + 含三类产品引用的方案 + 两个产品族，返回关键 id。"""
    proj = client.post(
        "/api/projects",
        json={
            "name": "D5 产品族编辑",
            "customer_demand_per_day": 400.0,
            "available_time_sec_per_day": 28800.0,
        },
    ).json()
    proj_id = proj["id"]
    alt_id = proj["alternatives"][0]["id"]
    graph = {
        "nodes": [
            {
                "id": "p1",
                "type": "process",
                "position": {"x": 0, "y": 0},
                "data": {
                    "label": "P1",
                    "cycleTimeSec": 40,
                    "productName": "阀体A, 阀体B",
                    "productEntries": [
                        {"productName": "阀体A", "cycleTimeSec": 40, "yieldPct": 100},
                        {"productName": "阀体B", "cycleTimeSec": 50, "yieldPct": 100},
                    ],
                    "setupMode": "matrix",
                    "setupMatrix": {"阀体A": {"阀体B": 600.0}, "阀体B": {"阀体A": 600.0}},
                },
            },
            {
                "id": "p2",
                "type": "process",
                "position": {"x": 100, "y": 0},
                "data": {
                    "label": "P2",
                    "cycleTimeSec": 30,
                    "productName": "V-A",
                    "productEntries": [
                        {"productName": "阀体A", "cycleTimeSec": 30, "yieldPct": 100}
                    ],
                },
            },
        ],
        "edges": [],
    }
    resp = client.put(f"/api/alternatives/{alt_id}", json={"graph": graph})
    assert resp.status_code == 200, resp.text

    prod_a = client.post(
        f"/api/projects/{proj_id}/products",
        json={"name": "阀体A", "sku_code": "V-A", "daily_demand": 650.0, "mix_ratio": 1.0},
    ).json()
    prod_b = client.post(
        f"/api/projects/{proj_id}/products",
        json={"name": "阀体B", "sku_code": "V-B", "daily_demand": 350.0, "mix_ratio": 0.5},
    ).json()
    return {"proj_id": proj_id, "alt_id": alt_id, "prod_a": prod_a["id"], "prod_b": prod_b["id"]}


def _d5_node_data(client: TestClient, alt_id: str, node_id: str) -> dict:
    graph = client.get(f"/api/alternatives/{alt_id}").json()["graph"]
    return next(n["data"] for n in graph["nodes"] if n["id"] == node_id)


def test_d5_35_non_name_fields_update_without_conflict(client: TestClient):
    """日需求 / 混线占比不涉及引用：被引用时也能直接更新，图谱引用不动。"""
    ids = _d5_setup(client)
    resp = client.put(
        f"/api/products/{ids['prod_a']}",
        json={"daily_demand": 700.0, "mix_ratio": 0.8},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "阀体A"
    assert body["sku_code"] == "V-A"
    assert body["daily_demand"] == pytest.approx(700.0)
    assert body["mix_ratio"] == pytest.approx(0.8)

    fetched = client.get(f"/api/projects/{ids['proj_id']}").json()
    prod = next(p for p in fetched["products"] if p["id"] == ids["prod_a"])
    assert prod["daily_demand"] == pytest.approx(700.0)
    assert prod["mix_ratio"] == pytest.approx(0.8)
    assert _d5_node_data(client, ids["alt_id"], "p1")["productName"] == "阀体A, 阀体B"


def test_d5_35_rename_referenced_product_blocked_without_cascade(client: TestClient):
    """改名会影响节点引用：默认 409，产品与图谱均保持原样。"""
    ids = _d5_setup(client)
    resp = client.put(f"/api/products/{ids['prod_a']}", json={"name": "阀体A2"})
    assert resp.status_code == 409, resp.text
    assert "正被以下节点引用" in resp.json()["detail"]

    fetched = client.get(f"/api/projects/{ids['proj_id']}").json()
    prod = next(p for p in fetched["products"] if p["id"] == ids["prod_a"])
    assert prod["name"] == "阀体A"
    assert _d5_node_data(client, ids["alt_id"], "p1")["productName"] == "阀体A, 阀体B"


def test_d5_35_rename_with_cascade_migrates_all_refs(client: TestClient):
    """cascade=true：productName token、productEntries、setupMatrix 行列键三处引用一并迁移并落库。"""
    ids = _d5_setup(client)
    resp = client.put(
        f"/api/products/{ids['prod_a']}?cascade=true",
        json={"name": "阀体A2", "sku_code": "V-A2"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "阀体A2"
    assert resp.json()["sku_code"] == "V-A2"

    p1 = _d5_node_data(client, ids["alt_id"], "p1")
    assert p1["productName"] == "阀体A2, 阀体B"
    assert [r["productName"] for r in p1["productEntries"]] == ["阀体A2", "阀体B"]
    assert p1["setupMatrix"] == {"阀体A2": {"阀体B": 600.0}, "阀体B": {"阀体A2": 600.0}}

    p2 = _d5_node_data(client, ids["alt_id"], "p2")
    assert p2["productName"] == "V-A2"  # 旧 SKU 引用一并迁移
    assert [r["productName"] for r in p2["productEntries"]] == ["阀体A2"]

    fetched = client.get(f"/api/projects/{ids['proj_id']}").json()
    prod_b = next(p for p in fetched["products"] if p["id"] == ids["prod_b"])
    assert prod_b["name"] == "阀体B"  # 其他产品族不受影响


def test_d5_35_rename_conflict_rejected_even_with_cascade(client: TestClient):
    """目标名称已被同一节点引用：即便 cascade=true 也拒绝，避免静默丢数据。"""
    ids = _d5_setup(client)
    resp = client.put(f"/api/products/{ids['prod_a']}?cascade=true", json={"name": "阀体B"})
    assert resp.status_code == 409, resp.text
    assert "重复的产品引用" in resp.json()["detail"]

    fetched = client.get(f"/api/projects/{ids['proj_id']}").json()
    prod = next(p for p in fetched["products"] if p["id"] == ids["prod_a"])
    assert prod["name"] == "阀体A"
    p1 = _d5_node_data(client, ids["alt_id"], "p1")
    assert p1["productName"] == "阀体A, 阀体B"
    assert p1["setupMatrix"] == {"阀体A": {"阀体B": 600.0}, "阀体B": {"阀体A": 600.0}}


def test_d5_35_rename_unreferenced_product_without_cascade(client: TestClient):
    """未被引用的产品族可直接改名，SKU 允许清空。"""
    ids = _d5_setup(client)
    prod_c = client.post(
        f"/api/projects/{ids['proj_id']}/products",
        json={"name": "阀体C", "sku_code": "V-C", "daily_demand": 100.0, "mix_ratio": 0.2},
    ).json()
    resp = client.put(f"/api/products/{prod_c['id']}", json={"name": "阀体C2", "sku_code": ""})
    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "阀体C2"
    assert resp.json()["sku_code"] == ""


def test_d5_35_update_validation_and_missing_product(client: TestClient):
    """未知产品 404；混线占比越界 422；纯空白名称 400 且产品保持原样。"""
    ids = _d5_setup(client)
    assert client.put("/api/products/does-not-exist", json={"name": "X"}).status_code == 404
    assert client.put(f"/api/products/{ids['prod_b']}", json={"mix_ratio": 1.5}).status_code == 422
    assert client.put(f"/api/products/{ids['prod_b']}", json={"name": "   "}).status_code == 400

    fetched = client.get(f"/api/projects/{ids['proj_id']}").json()
    prod_b = next(p for p in fetched["products"] if p["id"] == ids["prod_b"])
    assert prod_b["name"] == "阀体B"


def test_d5_35_product_name_unique_within_project(client: TestClient):
    """产品名唯一（复审拍板）：创建重名 409；改名撞名 409，cascade=true 也不能绕过。"""
    ids = _d5_setup(client)

    dup = client.post(
        f"/api/projects/{ids['proj_id']}/products",
        json={"name": " 阀体A ", "sku_code": "V-DUP", "daily_demand": 100.0, "mix_ratio": 0.1},
    )
    assert dup.status_code == 409, dup.text
    assert "已存在" in dup.json()["detail"]

    prod_c = client.post(
        f"/api/projects/{ids['proj_id']}/products",
        json={"name": "阀体C", "sku_code": "V-C", "daily_demand": 100.0, "mix_ratio": 0.2},
    ).json()
    resp = client.put(f"/api/products/{prod_c['id']}?cascade=true", json={"name": "阀体B"})
    assert resp.status_code == 409, resp.text
    assert "已存在" in resp.json()["detail"]

    fetched = client.get(f"/api/projects/{ids['proj_id']}").json()
    names = {p["id"]: p["name"] for p in fetched["products"]}
    assert names[prod_c["id"]] == "阀体C"
    assert names[ids["prod_b"]] == "阀体B"
    assert _d5_node_data(client, ids["alt_id"], "p1")["productName"] == "阀体A, 阀体B"


def test_d5_35_create_product_rejects_blank_name(client: TestClient):
    """创建时纯空白名称 400（与 PUT 口径一致），且不产生产品记录。"""
    ids = _d5_setup(client)
    resp = client.post(
        f"/api/projects/{ids['proj_id']}/products",
        json={"name": "   ", "sku_code": "V-BLANK", "daily_demand": 100.0, "mix_ratio": 0.1},
    )
    assert resp.status_code == 400, resp.text
    assert "不能为空" in resp.json()["detail"]

    fetched = client.get(f"/api/projects/{ids['proj_id']}").json()
    assert all(p["sku_code"] != "V-BLANK" for p in fetched["products"])
