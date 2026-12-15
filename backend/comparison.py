"""多方案（Alternative）KPI 并排对比引擎。"""

from __future__ import annotations

import json

from backend.kpi_engine import calculate_vsm_kpis
from backend.models import Alternative
from backend.schemas import (
    AlternativeCompareItem,
    CompareResponse,
    ProductOut,
    SimCompareItem,
    SimCompareResponse,
    SimulationResultOut,
    VsmGraph,
)


def compare_simulations(
    project_id: str,
    alternatives: list[Alternative],
    sim_map: dict[str, tuple[SimulationResultOut, bool]],
    baseline_id: str | None = None,
) -> SimCompareResponse:
    """以基线方案的离散仿真结果为参照，对比各方案实际产出、服务水平、前置期与 WIP 变化。"""
    if not alternatives:
        raise ValueError("项目中没有可供仿真对比的方案")

    baseline: Alternative | None = None
    if baseline_id:
        baseline = next((a for a in alternatives if a.id == baseline_id), None)
    if baseline is None:
        baseline = next((a for a in alternatives if a.is_main), alternatives[0])

    base_res, _ = sim_map[baseline.id]
    items: list[SimCompareItem] = []

    for alt in alternatives:
        res, from_cache = sim_map[alt.id]
        delta_tp = res.avg_daily_throughput - base_res.avg_daily_throughput
        delta_sl = res.service_level_pct - base_res.service_level_pct
        delta_lt = res.avg_lead_time_days - base_res.avg_lead_time_days
        lt_red = (
            ((base_res.avg_lead_time_days - res.avg_lead_time_days) / base_res.avg_lead_time_days) * 100.0
            if base_res.avg_lead_time_days > 0
            else 0.0
        )
        delta_wip = res.avg_wip_units - base_res.avg_wip_units
        wip_red = (
            ((base_res.avg_wip_units - res.avg_wip_units) / base_res.avg_wip_units) * 100.0
            if base_res.avg_wip_units > 0
            else 0.0
        )
        items.append(
            SimCompareItem(
                alternative_id=alt.id,
                name=alt.name,
                is_main=alt.is_main,
                from_cache=from_cache,
                result=res,
                delta_throughput=round(delta_tp, 1),
                delta_service_level_pct=round(delta_sl, 2),
                delta_lead_time_days=round(delta_lt, 3),
                lead_time_reduction_pct=round(lt_red, 2),
                delta_wip_units=round(delta_wip, 1),
                wip_reduction_pct=round(wip_red, 2),
            )
        )

    return SimCompareResponse(
        project_id=project_id,
        baseline_id=baseline.id,
        baseline_name=baseline.name,
        items=items,
    )


def compare_alternatives(
    project_id: str,
    alternatives: list[Alternative],
    baseline_id: str | None = None,
    shift_calendars: dict[str, float] | None = None,
    products: list[ProductOut] | None = None,
) -> CompareResponse:
    """以基线方案为参照，计算各方案的绝对差值与改善百分比。"""
    if not alternatives:
        raise ValueError("项目中没有可供对比的方案")

    kpi_map = {}
    for alt in alternatives:
        graph = VsmGraph.model_validate(json.loads(alt.graph_json))
        kpi_map[alt.id] = calculate_vsm_kpis(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            shift_calendars=shift_calendars,
            products=products,
        )

    baseline: Alternative | None = None
    if baseline_id:
        baseline = next((a for a in alternatives if a.id == baseline_id), None)
    if baseline is None:
        baseline = next((a for a in alternatives if a.is_main), alternatives[0])

    base_kpi = kpi_map[baseline.id]
    items: list[AlternativeCompareItem] = []

    for alt in alternatives:
        kpi = kpi_map[alt.id]
        delta_lt_days = kpi.total_lead_time_days - base_kpi.total_lead_time_days
        lt_red_pct = (
            ((base_kpi.total_lead_time_days - kpi.total_lead_time_days) / base_kpi.total_lead_time_days) * 100.0
            if base_kpi.total_lead_time_days > 0
            else 0.0
        )
        delta_wip = kpi.total_wip_units - base_kpi.total_wip_units
        wip_red_pct = (
            ((base_kpi.total_wip_units - kpi.total_wip_units) / base_kpi.total_wip_units) * 100.0
            if base_kpi.total_wip_units > 0
            else 0.0
        )
        items.append(
            AlternativeCompareItem(
                alternative_id=alt.id,
                name=alt.name,
                is_main=alt.is_main,
                kpis=kpi,
                delta_lead_time_days=round(delta_lt_days, 3),
                lead_time_reduction_pct=round(lt_red_pct, 2),
                delta_va_ratio_pct=round(kpi.va_ratio_pct - base_kpi.va_ratio_pct, 3),
                delta_wip_units=round(delta_wip, 1),
                wip_reduction_pct=round(wip_red_pct, 2),
                delta_bottleneck_ct_sec=round(
                    kpi.bottleneck_effective_ct_sec - base_kpi.bottleneck_effective_ct_sec, 2
                ),
                delta_capacity_per_day=round(
                    kpi.theoretical_daily_capacity - base_kpi.theoretical_daily_capacity, 1
                ),
                delta_operators=kpi.total_operators - base_kpi.total_operators,
            )
        )

    return CompareResponse(
        project_id=project_id,
        baseline_id=baseline.id,
        baseline_name=baseline.name,
        items=items,
    )
