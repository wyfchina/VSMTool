"""供应链韧性与扰动情景评估引擎（Phase 3 · 复用本地 DES 内核）。

使用相同随机种子集合分别运行「正常基线」与「扰动情景」，
定量评估冲击吸收时间（TTS）、恢复时间（TTR）、缺货损失与韧性综合评分。
"""

from __future__ import annotations

import math

from backend.schemas import (
    DisruptionSpec,
    ProductOut,
    ResilienceCompareRequest,
    ResilienceCompareResponse,
    ResilienceDayPointOut,
    ResilienceRequest,
    ResilienceResultOut,
    ResilienceStrategyItemOut,
    SimulationConfigIn,
    SimulationResultOut,
    VsmGraph,
)
from backend.sim_engine import run_discrete_simulation


def _evaluate_disruption_against_baseline(
    graph: VsmGraph,
    customer_demand_per_day: float,
    baseline: SimulationResultOut,
    disrupted: SimulationResultOut,
    disruption: DisruptionSpec,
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
        d_so = dp.stockout_units if dp else 0.0

        recovery_series.append(
            ResilienceDayPointOut(
                day=d,
                baseline_output=b_out,
                disrupted_output=d_out,
                baseline_wip=b_wip,
                disrupted_wip=d_wip,
                disrupted_stockouts=d_so,
            )
        )

        if d >= start_day_idx:
            loss = max(0.0, b_out - d_out) + d_so
            # 若日产出比基线下降超过 6% 或发生明显缺货，认为冲击已传导至客户交付端
            impacted = (b_out > 0 and d_out < b_out * 0.94) or (d_so > max(5.0, customer_demand_per_day * 0.02))
            if impacted:
                if first_impact_day is None:
                    first_impact_day = d
                last_impact_day = d
            if d >= start_day_idx and b_out > d_out:
                total_lost_units += max(0.0, b_out - d_out)
            elif d >= start_day_idx and d_so > 0:
                total_lost_units += loss * 0.25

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
    tp_ratio = (
        disrupted.avg_daily_throughput / baseline.avg_daily_throughput
        if baseline.avg_daily_throughput > 0
        else 1.0
    )

    # 综合韧性分（0-100）：服务水平保留度 + 产出保持率 - 失能惩罚
    raw_score = (
        0.50 * max(0.0, 100.0 - service_drop * 2.2)
        + 0.35 * min(100.0, tp_ratio * 100.0)
        + 0.15 * max(0.0, 100.0 - ttr_days * 6.0)
    )
    resilience_score = round(max(0.0, min(100.0, raw_score)), 1)

    if resilience_score >= 80.0 and service_drop <= 5.0:
        risk_level = "低风险"
    elif resilience_score >= 55.0:
        risk_level = "中风险"
    else:
        risk_level = "高风险"

    target_label = "全局供应链"
    if disruption.target_node_id:
        node = next((n for n in graph.nodes if n.id == disruption.target_node_id), None)
        if node is not None:
            target_label = str(node.data.get("label") or node.id)
    elif disruption.disruption_type == "machine_breakdown":
        target_label = baseline.sim_bottleneck_label or "瓶颈工序"
    elif disruption.disruption_type == "supplier_outage":
        target_label = "上游供应商"
    elif disruption.disruption_type == "demand_surge":
        target_label = "客户端需求"
    elif disruption.disruption_type == "transport_delay":
        target_label = "外部物流运输"

    return ResilienceResultOut(
        baseline_daily_throughput=baseline.avg_daily_throughput,
        disrupted_daily_throughput=disrupted.avg_daily_throughput,
        baseline_service_level_pct=baseline.service_level_pct,
        disrupted_service_level_pct=disrupted.service_level_pct,
        service_level_drop_pct=round(service_drop, 2),
        total_lost_units=round(total_lost_units, 1),
        time_to_survive_days=round(tts_days, 2),
        time_to_recover_days=round(ttr_days, 2),
        resilience_score=resilience_score,
        risk_level=risk_level,
        target_node_label=target_label,
        recovery_series=recovery_series,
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
    warmup = min(request.warmup_days, max(0.0, request.disruption.start_day - 1.0))
    sim_cfg = SimulationConfigIn(
        sim_days=request.sim_days,
        warmup_days=warmup,
        replications=request.replications,
        base_seed=request.base_seed,
        ct_cv=0.08,
        mttr_min=20.0,
        enable_breakdowns=True,
        enable_rework=False,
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
        disruption=request.disruption,
    )

    return _evaluate_disruption_against_baseline(
        graph=graph,
        customer_demand_per_day=customer_demand_per_day,
        baseline=baseline,
        disrupted=disrupted,
        disruption=request.disruption,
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
    warmup = min(request.warmup_days, max(0.0, request.disruption.start_day - 1.0))
    sim_cfg = SimulationConfigIn(
        sim_days=request.sim_days,
        warmup_days=warmup,
        replications=request.replications,
        base_seed=request.base_seed,
        ct_cv=0.08,
        mttr_min=20.0,
        enable_breakdowns=True,
        enable_rework=False,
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
        strat_disruption = request.disruption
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
            strat_disruption = request.disruption.model_copy(
                update={"severity": max(0.05, min(3.0, request.disruption.severity * (1.0 - share)))}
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
