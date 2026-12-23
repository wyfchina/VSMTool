"""流动诊断共享服务（V1.1.1）：REST 路由与 MCP 工具共用同一套输入版本判定与计算流程。

输入版本判定（审核 3.1「历史仿真与当前模型隔离不足」）：
- 仿真记录带输入快照 → 静态基准按**快照输入**计算（``static_basis = snapshot``），
  并列出快照与当前画布的差异（``input_changed_reasons``）；
- 无快照但指纹与「当前输入 + 该次配置」一致 → ``fingerprint_matched``；
- 无快照且指纹不一致 → ``current_unverified``：本次**不使用该次仿真的运行点**
  （审核 T1.9，禁止跨版本混算），全部指标按当前画布静态估算；
- 没有任何仿真记录 → 按当前画布（``current``）。

每日有效工作时间（审核 T1.10，复审意见 A 已统一为唯一规则）：优先取**该次仿真实际采用的**
``daily_working_sec``，结果字段缺失时才回退到输入快照记录的班次覆盖工时，两者都没有时使用画布
可用工时；统一交给 ``compute_flow_diagnostics`` 的 ``effective_available_time_sec_per_day``，
保证 r_b / T0 / TH / CT 换算与前端展示同口径。

仿真结果本身是否可作为新口径使用，由 ``factory_physics`` 按 ``flow_metrics_basis``
与边界身份（类型 / 起止 / 包含节点）判定；旧口径结果只做降级展示，不参与守恒与利特尔检验，
也不参与当前基准比较与瓶颈、过量投料、阻塞、饥饿等动态诊断（复审意见 B）。

显式传入 ``simulation_run_id`` 时只读该记录，且要求记录已完成、结果非空（复审意见 C）；
默认则取最新一条已完成且有结果的记录。
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.factory_physics import compute_flow_diagnostics
from backend.input_snapshot import canonical_json, graph_hash_from_raw, snapshot_inputs
from backend.models import Alternative, InputSnapshot, Project, SimulationRun
from backend.schemas import (
    FlowBoundaryKind,
    FlowDiagnosticsOut,
    ProductOut,
    SimulationConfigIn,
    SimulationResultOut,
    VsmGraph,
)
from backend.sim_cache import build_sim_fingerprint


def load_stored_sim_result(raw: Any) -> SimulationResultOut:
    """读取历史/导入的仿真结果，缺失的口径字段显式标记为 ``legacy``。

    P1-4 口径修复之前生成的结果没有 ``on_time_delivery_basis`` 字段，模型校验会默认填成
    ``fill_rate``；这里显式标记为 ``legacy``，避免前端把旧口径结果标注成新口径。
    P0-5 之前的结果没有 ``static_capacity_basis`` 字段（校验默认填 ``network_max_flow``），
    同样标记为 ``legacy``，避免与「可交付量」口径的结果并列比较。
    P2 之前的结果没有 ``backorder_mode`` 字段（校验默认填 ``legacy``），这里显式再标记一次，
    与上面两项保持同一写法。
    V1.1 之前的结果没有 ``flow_metrics_basis`` / ``lead_time_basis`` 字段（校验默认分别填
    ``legacy_buffer_only`` / ``observed``），这里把前置期来源显式标为 ``legacy``，避免把
    「无样本反推」的历史结果当成实测值。
    V1.1.1 之前的结果 ``flow_metrics_basis`` 为 ``v1.1_boundary_aligned``（或缺字段），
    由 ``compute_flow_diagnostics`` 统一按历史口径降级，不会被当作新口径结果复用。
    """
    res = SimulationResultOut.model_validate(raw)
    if isinstance(raw, dict):
        if "on_time_delivery_basis" not in raw:
            res = res.model_copy(update={"on_time_delivery_basis": "legacy"})
        if "static_capacity_basis" not in raw:
            res = res.model_copy(update={"static_capacity_basis": "legacy"})
        if "backorder_mode" not in raw:
            res = res.model_copy(update={"backorder_mode": "legacy"})
        if "flow_metrics_basis" not in raw:
            res = res.model_copy(update={"flow_metrics_basis": "legacy_buffer_only"})
        if "lead_time_basis" not in raw:
            res = res.model_copy(update={"lead_time_basis": "legacy"})
    return res


_EMPTY_RESULT_JSON = ("", "{}")


def _resolve_run(db: Session, alt_id: str, run_id: str | None) -> SimulationRun | None:
    """显式指定时只读该记录，否则取最新一条已完成且有结果的记录。

    显式指定的记录必须已完成且结果非空（复审意见 C）：``running`` / ``failed`` 或结果为空的
    记录直接抛 ``LookupError`` 给出明确原因，不继续解析结果 JSON。
    """
    if run_id:
        run = db.get(SimulationRun, run_id)
        if run is None or run.alternative_id != alt_id:
            raise LookupError("仿真记录不存在")
        if run.status != "completed":
            raise LookupError(f"仿真记录尚未完成（当前状态：{run.status}），无法用于流动诊断")
        if (run.result_json or "").strip() in _EMPTY_RESULT_JSON:
            raise LookupError("仿真记录没有结果数据，无法用于流动诊断")
        return run
    return db.scalar(
        select(SimulationRun)
        .where(
            SimulationRun.alternative_id == alt_id,
            SimulationRun.status == "completed",
            SimulationRun.result_json.notin_(_EMPTY_RESULT_JSON),
        )
        .order_by(SimulationRun.created_at.desc(), SimulationRun.id.desc())
        .limit(1)
    )


def _input_changed_reasons(
    snap: InputSnapshot,
    alt: Alternative,
    current_graph_hash: str | None,
    products: list[ProductOut],
    cal_map: dict[str, float],
) -> list[str]:
    """列出快照输入与当前画布输入之间的差异（用于提示「这条结果基于哪一版输入」）。"""
    reasons: list[str] = []
    if current_graph_hash is not None and current_graph_hash != snap.graph_hash:
        reasons.append("图谱结构已变更")
    if abs(float(snap.customer_demand_per_day) - float(alt.customer_demand_per_day)) > 1e-6:
        reasons.append("客户需求已变更")
    if (
        abs(float(snap.available_time_sec_per_day) - float(alt.available_time_sec_per_day)) > 1e-6
    ):
        reasons.append("每日可用工时已变更")
    try:
        snap_products = json.loads(snap.products_json or "[]")
    except json.JSONDecodeError:
        snap_products = []
    cur_products = [p.model_dump(mode="json") for p in products]
    if canonical_json(snap_products) != canonical_json(cur_products):
        reasons.append("产品与品种需求已变更")
    try:
        snap_cal = json.loads(snap.shift_calendars_json or "{}")
    except json.JSONDecodeError:
        snap_cal = {}
    cur_cal = {str(k): round(float(v), 6) for k, v in sorted(cal_map.items())}
    if canonical_json(snap_cal) != canonical_json(cur_cal):
        reasons.append("班次日历已变更")
    return reasons


def _fingerprint_matches(
    run: SimulationRun,
    graph: VsmGraph,
    alt: Alternative,
    products: list[ProductOut],
    cal_map: dict[str, float],
) -> bool:
    """无快照时，用「当前输入 + 该次配置」重算指纹，判断该记录是否仍对应当前输入。"""
    if not run.fingerprint:
        return False
    try:
        cfg = SimulationConfigIn.model_validate(json.loads(run.config_json or "{}"))
    except (ValidationError, json.JSONDecodeError, TypeError, ValueError):
        return False
    override = cal_map.get(cfg.shift_calendar_id) if cfg.shift_calendar_id else None
    fp = build_sim_fingerprint(
        graph=graph,
        customer_demand_per_day=alt.customer_demand_per_day,
        available_time_sec_per_day=alt.available_time_sec_per_day,
        config=cfg,
        products=products,
        shift_calendars=cal_map,
        daily_working_sec_override=override,
    )
    return fp == run.fingerprint


def build_flow_diagnostics_for_alternative(
    db: Session,
    alt: Alternative,
    *,
    shift_calendars: dict[str, float] | None = None,
    boundary: FlowBoundaryKind = "manufacturing",
    simulation_run_id: str | None = None,
    subrange_start_id: str | None = None,
    subrange_end_id: str | None = None,
    force_curves: bool = False,
) -> FlowDiagnosticsOut:
    """为指定方案生成流动诊断；子区间非法时抛 ``ValueError``。

    仿真记录不存在，或显式指定的记录未完成 / 结果为空时抛 ``LookupError``（复审意见 C）。
    """
    proj = db.get(Project, alt.project_id)
    products = [ProductOut.model_validate(p) for p in (proj.products if proj is not None else [])]
    cal_map = {str(k): float(v) for k, v in (shift_calendars or {}).items()}
    current_graph = VsmGraph.model_validate(json.loads(alt.graph_json or '{"nodes":[],"edges":[]}'))
    try:
        current_graph_hash = graph_hash_from_raw(alt.graph_json)
    except (ValidationError, json.JSONDecodeError, TypeError, ValueError):
        current_graph_hash = None

    run = _resolve_run(db, alt.id, simulation_run_id)
    if run is None:
        return compute_flow_diagnostics(
            graph=current_graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            shift_calendars=cal_map,
            products=products,
            boundary=boundary,
            simulation=None,
            subrange_start_id=subrange_start_id,
            subrange_end_id=subrange_end_id,
            force_curves=force_curves,
            static_basis="current",
        )

    sim_result = load_stored_sim_result(json.loads(run.result_json))
    snap = db.get(InputSnapshot, run.snapshot_id) if run.snapshot_id else None
    # V1.2 T2.2：波动性推导需要该次仿真的配置（ct_cv / mttr_min / 是否启用故障）；
    # 配置缺失或无法解析时按静态默认值计算（compute_flow_diagnostics 内部仅在采用仿真运行点时使用）
    sim_config: SimulationConfigIn | None = None
    try:
        sim_config = SimulationConfigIn.model_validate(json.loads(run.config_json or "{}"))
    except (ValidationError, json.JSONDecodeError, TypeError, ValueError):
        sim_config = None

    base_graph = current_graph
    base_demand = alt.customer_demand_per_day
    base_avail = alt.available_time_sec_per_day
    base_products = products
    base_cal = cal_map
    static_basis = "current"
    reasons: list[str] = []
    note: str | None = None
    graph_changed = False
    # T1.10：本次诊断实际使用的每日有效工作时间（仿真覆盖工时 > 快照覆盖工时 > 画布可用工时）
    effective_avail: float | None = None
    snapshot_override: float | None = None

    if snap is not None:
        static_basis = "snapshot"
        inputs = snapshot_inputs(snap)
        base_graph = inputs["graph"]
        base_products = inputs["products"]
        base_cal = inputs["shift_calendars"]
        base_demand = inputs["customer_demand_per_day"]
        base_avail = inputs["available_time_sec_per_day"]
        raw_override = inputs.get("daily_working_sec_override")
        if raw_override:
            snapshot_override = float(raw_override)
        graph_changed = current_graph_hash is not None and current_graph_hash != snap.graph_hash
        reasons = _input_changed_reasons(snap, alt, current_graph_hash, products, cal_map)
        if reasons:
            note = (
                "静态基准按该次仿真的输入快照计算；当前画布与快照存在差异：" + "、".join(reasons) + "。"
            )
    elif _fingerprint_matches(run, current_graph, alt, products, cal_map):
        static_basis = "fingerprint_matched"
    else:
        static_basis = "current_unverified"
        note = (
            "该仿真记录没有保存输入快照，无法确认它与当前画布的输入一致："
            "本次不使用该次仿真的运行点，全部指标按当前画布静态估算，仅供参考。"
        )

    if static_basis == "current_unverified":
        # T1.9：无快照且未核验 → 禁止把历史仿真与当前画布混算
        sim_result = None
        graph_changed = False
    else:
        # T1.10（复审意见 A）：唯一规则 = 该次仿真实际采用的有效工时优先，
        # 结果字段缺失时才回退到输入快照记录的班次覆盖工时，两者都没有则用画布可用工时。
        if sim_result is not None and sim_result.daily_working_sec > 0:
            effective_avail = float(sim_result.daily_working_sec)
        elif snapshot_override:
            effective_avail = snapshot_override

    return compute_flow_diagnostics(
        graph=base_graph,
        customer_demand_per_day=base_demand,
        available_time_sec_per_day=base_avail,
        shift_calendars=base_cal,
        products=base_products,
        boundary=boundary,
        simulation=sim_result,
        simulation_run_id=run.id,
        simulation_graph_changed=graph_changed,
        subrange_start_id=subrange_start_id,
        subrange_end_id=subrange_end_id,
        force_curves=force_curves,
        static_basis=static_basis,
        input_changed_reasons=reasons,
        data_source_note=note,
        effective_available_time_sec_per_day=effective_avail,
        simulation_config=sim_config,
    )
