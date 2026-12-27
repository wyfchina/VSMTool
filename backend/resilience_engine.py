"""供应链韧性与扰动情景评估引擎（Phase 3 · 复用本地 DES 内核）。

使用相同随机种子集合分别运行「正常基线」与「扰动情景」，
定量评估冲击吸收时间（TTS）、恢复时间（TTR）、缺货损失与韧性综合评分。
"""

from __future__ import annotations

import math
from collections import deque

from backend.kpi_engine import MATERIAL_FLOW_KINDS
from backend.schemas import (
    DisruptionSpec,
    ProductOut,
    ResilienceCompareRequest,
    ResilienceCompareResponse,
    ResilienceDayPointOut,
    ResilienceRequest,
    ResilienceResultOut,
    ResilienceScoreFactorOut,
    ResilienceStrategyItemOut,
    SimulationConfigIn,
    SimulationResultOut,
    VsmGraph,
)
from backend.sim_engine import run_discrete_simulation

# 韧性综合评分权重与惩罚系数（与前端透明化明细共源）
WEIGHT_SERVICE = 0.50
WEIGHT_THROUGHPUT = 0.35
WEIGHT_RECOVERY = 0.15
SERVICE_DROP_PENALTY = 2.2
RECOVERY_DAY_PENALTY = 6.0
IMPACT_OUTPUT_DROP_RATIO = 0.94
IMPACT_MIN_STOCKOUT_UNITS = 5.0
IMPACT_STOCKOUT_DEMAND_RATIO = 0.02

# 韧性评分中「交付保持度」所用指标：on_time_delivery（交付达成率，默认）| service_level（即时满足率）
# 回退口径只需改这一处常量。
SERVICE_RETENTION_METRIC = "on_time_delivery"

_PROCESS_NODE_TYPES = {"process", "assembly_process", "lead_process"}
_SUPPLIER_SCOPED_TYPES = {"supplier_outage", "transport_delay"}


def _material_adj(graph: VsmGraph) -> dict[str, list[str]]:
    """仅保留物料流连线的有向邻接表（与仿真编译口径一致）。"""
    adj: dict[str, list[str]] = {}
    for edge in graph.edges:
        if str((edge.data or {}).get("flowKind", "push")) not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source != edge.target:
            adj.setdefault(edge.source, []).append(edge.target)
    return adj


def validate_disruption_target(graph: VsmGraph, disruption: DisruptionSpec) -> None:
    """校验扰动目标节点与扰动类型是否匹配；不匹配时抛 ValueError（由调用方转 400）。

    未指定目标节点时保持兼容：供应商/物流类扰动作用于全部供应商，设备故障按瓶颈工序，
    需求突增作用于全部客户需求。
    """
    target_id = (disruption.target_node_id or "").strip()
    if not target_id:
        return

    node = next((n for n in graph.nodes if n.id == target_id), None)
    if node is None:
        raise ValueError(f"扰动目标节点「{target_id}」在图谱中不存在")

    dtype = disruption.disruption_type
    if dtype == "machine_breakdown":
        if node.type not in _PROCESS_NODE_TYPES:
            raise ValueError("设备故障扰动的目标节点必须是工序节点")
        return
    if dtype == "demand_surge":
        if node.type != "customer":
            raise ValueError("需求突增扰动的目标节点必须是客户节点")
        return
    if dtype in _SUPPLIER_SCOPED_TYPES:
        if node.type == "supplier":
            return
        adj = _material_adj(graph)
        for sup in graph.nodes:
            if sup.type != "supplier":
                continue
            seen = {sup.id}
            queue: deque[str] = deque([sup.id])
            while queue:
                curr = queue.popleft()
                for nxt in adj.get(curr, []):
                    if nxt not in seen:
                        seen.add(nxt)
                        queue.append(nxt)
            if target_id in seen:
                return
        raise ValueError(f"扰动目标节点「{target_id}」未匹配到任何供应商补货路径")


def validate_resilience_request(request: ResilienceRequest | ResilienceCompareRequest) -> None:
    """校验韧性请求的跨字段约束；不满足时抛 ValueError（由调用方转 400）。"""
    # 整改 C4（R2-04）：布尔值不得当作复制次数 / 随机种子。Pydantic 的 before-validator 只覆盖
    # 正常构造路径；绕过校验（model_copy / model_construct）时在此显式拒绝，与仿真内核口径一致。
    if isinstance(request.replications, bool) or isinstance(request.base_seed, bool):
        raise ValueError("replications 与 base_seed 必须是整数，不能传入布尔值")
    if request.warmup_days >= request.sim_days:
        raise ValueError("预热天数（warmup_days）必须小于总仿真天数（sim_days）")
    if request.disruption.start_day >= request.sim_days:
        raise ValueError("扰动开始日（start_day）必须早于总仿真天数（sim_days），否则扰动不会发生")


def _clip_disruption(disruption: DisruptionSpec, sim_days: float) -> tuple[DisruptionSpec, float]:
    """把扰动窗口截断到仿真期内，返回（生效扰动, 被截断天数）。"""
    end_day = disruption.start_day + disruption.duration_days
    if end_day <= sim_days:
        return disruption, 0.0
    eff_duration = max(0.0, sim_days - disruption.start_day)
    return disruption.model_copy(update={"duration_days": eff_duration}), end_day - sim_days


def _evaluate_disruption_against_baseline(
    graph: VsmGraph,
    customer_demand_per_day: float,
    baseline: SimulationResultOut,
    disrupted: SimulationResultOut,
    disruption: DisruptionSpec,
    clipped_days: float = 0.0,
) -> ResilienceResultOut:
    """根据同一基线与受扰仿真结果计算 TTS、TTR、缺货损失与综合韧性评分。"""
    base_daily = {p.day: p for p in baseline.daily_series}
    dis_daily = {p.day: p for p in disrupted.daily_series}
    all_days = sorted(set(base_daily.keys()) | set(dis_daily.keys()))

    recovery_series: list[ResilienceDayPointOut] = []
    start_day_idx = max(1, math.ceil(disruption.start_day))
    end_day_idx = max(start_day_idx, math.ceil(disruption.start_day + disruption.duration_days))

    first_impact_day: int | None = None
    last_impact_day: int | None = None
    total_lost_units = 0.0

    for d in all_days:
        bp = base_daily.get(d)
        dp = dis_daily.get(d)
        b_out = bp.output_units if bp else 0.0
        d_out = dp.output_units if dp else 0.0
        b_wip = bp.avg_wip if bp else 0.0
        d_wip = dp.avg_wip if dp else 0.0
        b_so = bp.stockout_units if bp else 0.0
        d_so = dp.stockout_units if dp else 0.0
        b_bo = bp.backorder_units if bp else None
        d_bo = dp.backorder_units if dp else None

        recovery_series.append(
            ResilienceDayPointOut(
                day=d,
                baseline_output=b_out,
                disrupted_output=d_out,
                baseline_wip=b_wip,
                disrupted_wip=d_wip,
                disrupted_stockouts=d_so,
                baseline_backorder_units=b_bo,
                disrupted_backorder_units=d_bo,
            )
        )

        if d >= start_day_idx:
            # 统一失产口径：每日取「产出净缺口」与「新增缺货量」较大者，避免减产与缺货重复计数
            day_loss = max(0.0, b_out - d_out, d_so - b_so)
            total_lost_units += day_loss
            # 若日产出比基线下降超过 6% 或发生明显缺货，认为冲击已传导至客户交付端
            impacted = (
                b_out > 0 and d_out < b_out * IMPACT_OUTPUT_DROP_RATIO
            ) or (
                d_so > max(IMPACT_MIN_STOCKOUT_UNITS, customer_demand_per_day * IMPACT_STOCKOUT_DEMAND_RATIO)
            )
            if impacted:
                if first_impact_day is None:
                    first_impact_day = d
                last_impact_day = d

    # TTS：从扰动开始到首次影响客户端交付的时间；若全程未被击穿，TTS 至少覆盖整个扰动持续期
    if first_impact_day is None:
        tts_days = disruption.duration_days
        ttr_days = 0.0
    else:
        tts_days = max(0.0, float(first_impact_day - start_day_idx))
        # TTR：从扰动开始到产出与交付完全恢复至基线 94% 以上所需的天数
        last_d = last_impact_day or end_day_idx
        ttr_days = max(0.5, float(last_d - start_day_idx + 1))

    service_drop = max(0.0, baseline.service_level_pct - disrupted.service_level_pct)
    otd_drop = max(0.0, baseline.on_time_delivery_pct - disrupted.on_time_delivery_pct)
    retention_drop = otd_drop if SERVICE_RETENTION_METRIC == "on_time_delivery" else service_drop
    retention_name = "交付达成率保持度" if SERVICE_RETENTION_METRIC == "on_time_delivery" else "服务水平保持度"
    tp_ratio = (
        disrupted.avg_daily_throughput / baseline.avg_daily_throughput
        if baseline.avg_daily_throughput > 0
        else 1.0
    )

    # 综合韧性分（0-100）：交付保持度 + 产出保持率 + 恢复速度
    s_sub = max(0.0, min(100.0, 100.0 - retention_drop * SERVICE_DROP_PENALTY))
    tp_sub = max(0.0, min(100.0, tp_ratio * 100.0))
    rec_sub = max(0.0, min(100.0, 100.0 - ttr_days * RECOVERY_DAY_PENALTY))

    s_weighted = round(WEIGHT_SERVICE * s_sub, 1)
    tp_weighted = round(WEIGHT_THROUGHPUT * tp_sub, 1)
    rec_weighted = round(WEIGHT_RECOVERY * rec_sub, 1)
    raw_score = WEIGHT_SERVICE * s_sub + WEIGHT_THROUGHPUT * tp_sub + WEIGHT_RECOVERY * rec_sub
    resilience_score = round(max(0.0, min(100.0, raw_score)), 1)

    score_breakdown = [
        ResilienceScoreFactorOut(
            name=retention_name,
            weight_pct=round(WEIGHT_SERVICE * 100.0, 1),
            raw_metric=f"降幅 {retention_drop:.1f}%",
            sub_score=round(s_sub, 1),
            weighted_score=s_weighted,
            formula_note=f"max(0, 100 - 降幅 × {SERVICE_DROP_PENALTY})",
        ),
        ResilienceScoreFactorOut(
            name="日均产出保持率",
            weight_pct=round(WEIGHT_THROUGHPUT * 100.0, 1),
            raw_metric=f"保持率 {tp_ratio * 100.0:.1f}%",
            sub_score=round(tp_sub, 1),
            weighted_score=tp_weighted,
            formula_note="min(100, 受扰日均产出 / 基线日均产出 × 100)",
        ),
        ResilienceScoreFactorOut(
            name="冲击恢复速度",
            weight_pct=round(WEIGHT_RECOVERY * 100.0, 1),
            raw_metric=f"TTR {ttr_days:.1f} 天",
            sub_score=round(rec_sub, 1),
            weighted_score=rec_weighted,
            formula_note=f"max(0, 100 - TTR × {RECOVERY_DAY_PENALTY})",
        ),
    ]

    if resilience_score >= 80.0 and retention_drop <= 5.0:
        risk_level = "低风险"
    elif resilience_score >= 55.0:
        risk_level = "中风险"
    else:
        risk_level = "高风险"

    target_id = (disruption.target_node_id or "").strip()
    node = next((n for n in graph.nodes if n.id == target_id), None) if target_id else None
    if node is not None:
        target_label = str(node.data.get("label") or node.id)
    elif disruption.disruption_type == "machine_breakdown":
        target_label = f"{baseline.sim_bottleneck_label or '瓶颈工序'}（未指定，按瓶颈工序）"
    elif disruption.disruption_type == "supplier_outage":
        target_label = "全部供应商（未指定）"
    elif disruption.disruption_type == "demand_surge":
        target_label = "全部客户需求（未指定）"
    elif disruption.disruption_type == "transport_delay":
        target_label = "全部物流路径（未指定）"
    else:
        target_label = "全局供应链"

    # P2 欠交清零天数：扰动开始后，受扰欠交首次回到 0 所经过的天数；
    # 0 = 扰动开始后全程无欠交；None = 仿真期内未清零
    backorder_clear_day: float | None = 0.0
    if (disrupted.backorder_peak_units or 0.0) > 0.0:
        seen_backlog = False
        backorder_clear_day = None
        for d in all_days:
            if d < start_day_idx:
                continue
            dp = dis_daily.get(d)
            units = (dp.backorder_units or 0.0) if dp else 0.0
            if units > 0.0:
                seen_backlog = True
            elif seen_backlog:
                backorder_clear_day = float(d - start_day_idx)
                break
        if not seen_backlog:
            backorder_clear_day = 0.0

    return ResilienceResultOut(
        baseline_daily_throughput=baseline.avg_daily_throughput,
        disrupted_daily_throughput=disrupted.avg_daily_throughput,
        baseline_service_level_pct=baseline.service_level_pct,
        disrupted_service_level_pct=disrupted.service_level_pct,
        service_level_drop_pct=round(service_drop, 2),
        baseline_on_time_delivery_pct=baseline.on_time_delivery_pct,
        disrupted_on_time_delivery_pct=disrupted.on_time_delivery_pct,
        on_time_delivery_drop_pct=round(otd_drop, 2),
        on_time_delivery_basis=baseline.on_time_delivery_basis,
        total_lost_units=round(total_lost_units, 1),
        time_to_survive_days=round(tts_days, 2),
        time_to_recover_days=round(ttr_days, 2),
        resilience_score=resilience_score,
        risk_level=risk_level,
        target_node_label=target_label,
        recovery_series=recovery_series,
        score_breakdown=score_breakdown,
        disruption_clipped_days=round(clipped_days, 2),
        backorder_mode=disrupted.backorder_mode,
        baseline_final_delivery_rate_pct=baseline.final_delivery_rate_pct,
        disrupted_final_delivery_rate_pct=disrupted.final_delivery_rate_pct,
        disrupted_backorder_peak_units=disrupted.backorder_peak_units,
        disrupted_backorder_end_units=disrupted.backorder_end_units,
        backorder_clear_day=backorder_clear_day,
    )


def run_resilience_analysis(
    graph: VsmGraph,
    customer_demand_per_day: float,
    available_time_sec_per_day: float,
    request: ResilienceRequest,
    products: list[ProductOut] | None = None,
    daily_working_sec_override: float | None = None,
    shift_calendars: dict[str, float] | None = None,
) -> ResilienceResultOut:
    """运行基线 vs 扰动同种子对照仿真，计算 TTS、TTR 与韧性综合评分。"""
    validate_resilience_request(request)
    eff_disruption, clipped_days = _clip_disruption(request.disruption, request.sim_days)
    warmup = min(request.warmup_days, max(0.0, eff_disruption.start_day - 1.0))
    sim_cfg = SimulationConfigIn(
        sim_days=request.sim_days,
        warmup_days=warmup,
        replications=request.replications,
        base_seed=request.base_seed,
        ct_cv=request.ct_cv,
        mttr_min=request.mttr_min,
        enable_breakdowns=request.enable_breakdowns,
        enable_rework=request.enable_rework,
        enable_backorder=request.enable_backorder,
        shift_calendar_id=request.shift_calendar_id,
    )

    baseline = run_discrete_simulation(
        graph=graph,
        customer_demand_per_day=customer_demand_per_day,
        available_time_sec_per_day=available_time_sec_per_day,
        config=sim_cfg,
        products=products,
        daily_working_sec_override=daily_working_sec_override,
        shift_calendars=shift_calendars,
        disruption=None,
    )
    disrupted = run_discrete_simulation(
        graph=graph,
        customer_demand_per_day=customer_demand_per_day,
        available_time_sec_per_day=available_time_sec_per_day,
        config=sim_cfg,
        products=products,
        daily_working_sec_override=daily_working_sec_override,
        shift_calendars=shift_calendars,
        disruption=eff_disruption,
    )

    return _evaluate_disruption_against_baseline(
        graph=graph,
        customer_demand_per_day=customer_demand_per_day,
        baseline=baseline,
        disrupted=disrupted,
        disruption=eff_disruption,
        clipped_days=clipped_days,
    )


def compare_resilience_strategies(
    alternative_id: str,
    graph: VsmGraph,
    customer_demand_per_day: float,
    available_time_sec_per_day: float,
    request: ResilienceCompareRequest,
    products: list[ProductOut] | None = None,
    daily_working_sec_override: float | None = None,
    shift_calendars: dict[str, float] | None = None,
) -> ResilienceCompareResponse:
    """在同一随机种子与统一基线下对比多种供应链韧性应对策略（安全库存/双源/加班）。"""
    validate_resilience_request(request)
    eff_disruption, clipped_days = _clip_disruption(request.disruption, request.sim_days)
    warmup = min(request.warmup_days, max(0.0, eff_disruption.start_day - 1.0))
    sim_cfg = SimulationConfigIn(
        sim_days=request.sim_days,
        warmup_days=warmup,
        replications=request.replications,
        base_seed=request.base_seed,
        ct_cv=request.ct_cv,
        mttr_min=request.mttr_min,
        enable_breakdowns=request.enable_breakdowns,
        enable_rework=request.enable_rework,
        enable_backorder=request.enable_backorder,
        shift_calendar_id=request.shift_calendar_id,
    )

    baseline = run_discrete_simulation(
        graph=graph,
        customer_demand_per_day=customer_demand_per_day,
        available_time_sec_per_day=available_time_sec_per_day,
        config=sim_cfg,
        products=products,
        daily_working_sec_override=daily_working_sec_override,
        shift_calendars=shift_calendars,
        disruption=None,
    )

    base_work_sec = daily_working_sec_override if daily_working_sec_override is not None else available_time_sec_per_day
    raw_items: list[tuple[str, str, float, ResilienceResultOut]] = []

    for spec in request.strategies:
        strat_graph = graph
        strat_disruption = eff_disruption
        strat_work_override = daily_working_sec_override
        strat_cals = shift_calendars

        if spec.kind == "extra_safety_stock":
            factor = max(1.0, float(spec.param))
            strat_graph = graph.model_copy(deep=True)
            for node in strat_graph.nodes:
                if node.type in {"inventory", "supermarket", "fifo_lane"}:
                    d = node.data
                    qty = max(0.0, float(d.get("quantity") or 0.0))
                    new_qty = round(qty * factor)
                    d["quantity"] = new_qty
                    if "safetyStock" in d and d.get("safetyStock") is not None:
                        d["safetyStock"] = round(float(d.get("safetyStock") or 0.0) * factor)
                    if "maxCapacity" in d and d.get("maxCapacity"):
                        d["maxCapacity"] = max(float(new_qty), round(float(d["maxCapacity"]) * factor))
                    entries = d.get("productEntries")
                    if isinstance(entries, list):
                        for row in entries:
                            if isinstance(row, dict) and "quantity" in row:
                                row["quantity"] = round(max(0.0, float(row.get("quantity") or 0.0)) * factor)
        elif spec.kind == "dual_sourcing":
            share = min(0.95, max(0.05, float(spec.param)))
            strat_disruption = eff_disruption.model_copy(
                update={"severity": max(0.05, min(3.0, eff_disruption.severity * (1.0 - share)))}
            )
        elif spec.kind == "overtime_recovery":
            factor = max(1.0, float(spec.param))
            strat_work_override = base_work_sec * factor
            if shift_calendars:
                strat_cals = {k: v * factor for k, v in shift_calendars.items()}

        disrupted = run_discrete_simulation(
            graph=strat_graph,
            customer_demand_per_day=customer_demand_per_day,
            available_time_sec_per_day=available_time_sec_per_day,
            config=sim_cfg,
            products=products,
            daily_working_sec_override=strat_work_override,
            shift_calendars=strat_cals,
            disruption=strat_disruption,
        )
        res = _evaluate_disruption_against_baseline(
            graph=strat_graph,
            customer_demand_per_day=customer_demand_per_day,
            baseline=baseline,
            disrupted=disrupted,
            disruption=strat_disruption,
            clipped_days=clipped_days,
        )
        raw_items.append((spec.kind, spec.label, float(spec.param), res))

    none_res = next((item[3] for item in raw_items if item[0] == "none"), raw_items[0][3] if raw_items else None)
    items: list[ResilienceStrategyItemOut] = []
    for kind, label, param, res in raw_items:
        saved = round((none_res.total_lost_units - res.total_lost_units) if none_res else 0.0, 1)
        gain = round((res.resilience_score - none_res.resilience_score) if none_res else 0.0, 1)
        items.append(
            ResilienceStrategyItemOut(
                strategy_kind=kind,  # type: ignore[arg-type]
                strategy_label=label,
                param=param,
                result=res,
                saved_units_vs_none=saved,
                score_gain_vs_none=gain,
            )
        )

    return ResilienceCompareResponse(
        alternative_id=alternative_id,
        disruption=request.disruption,
        items=items,
    )
