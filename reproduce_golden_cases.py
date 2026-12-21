"""VSMTool 业务黄金案例复现脚本。

运行：
    python reproduce_golden_cases.py

输出各用例的静态 KPI、DES 吞吐与欠交/最终交付率指标，用于对照黄金案例文档中的“正确口径”与当前实现。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import SimulationConfigIn, VsmGraph
from backend.sim_engine import run_discrete_simulation

AVAIL = 28800.0


def proc(nid, label, ct, bom=1.0):
    return {"id": nid, "type": "process", "position": {"x": 0, "y": 0},
            "data": {"label": label, "productName": label, "isValueAdding": True,
                     "cycleTimeSec": ct, "changeoverTimeSec": 0, "batchSize": 1,
                     "transferQuantity": 1, "bomMultiplier": bom, "machines": 1,
                     "operators": 0, "uptimePct": 100, "yieldPct": 100,
                     "availabilityBasis": "processing_time", "exitStrategy": "first_free"}}


def inv(nid, label, qty):
    return {"id": nid, "type": "inventory", "position": {"x": 0, "y": 0},
            "data": {"label": label, "productName": label, "quantity": qty,
                     "delayTimeSec": 0, "maxCapacity": -1, "isFifo": False}}


def sup(nid, label):
    return {"id": nid, "type": "supplier", "position": {"x": 0, "y": 0},
            "data": {"label": label, "deliveryFrequencyDays": 1, "batchSize": 100000, "reliabilityPct": 100}}


def cust(nid, label):
    return {"id": nid, "type": "customer", "position": {"x": 0, "y": 0},
            "data": {"label": label, "dailyDemand": 0}}


def edge(eid, s, t, bom=None):
    data = {"flowKind": "push"}
    if bom is not None:
        data["bomMultiplier"] = bom
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": data}


def static(graph, demand):
    k = calculate_vsm_kpis(VsmGraph.model_validate(graph), customer_demand_per_day=demand,
                           available_time_sec_per_day=AVAIL)
    return k


def des(graph, demand, sim_days=40, warmup=10, enable_backorder=True):
    cfg = SimulationConfigIn(sim_days=sim_days, warmup_days=warmup, replications=1, base_seed=42,
                             ct_cv=0.0, mttr_min=20.0, enable_breakdowns=False, enable_rework=False,
                             enable_backorder=enable_backorder)
    return run_discrete_simulation(VsmGraph.model_validate(graph), customer_demand_per_day=demand,
                                   available_time_sec_per_day=AVAIL, config=cfg)


def print_backorder(r):
    print("  [BACKORDER] mode=%s  final_delivery=%s%%  on_time=%s%% (basis=%s)" %
          (r.backorder_mode, r.final_delivery_rate_pct, r.on_time_delivery_pct, r.on_time_delivery_basis))
    if r.backorder_mode == "legacy":
        return
    print("      end=%s  peak=%s  avg=%s  fulfilled=%s  delay_avg=%s天  delay_p95=%s天" %
          (r.backorder_end_units, r.backorder_peak_units, r.backorder_avg_units,
           r.backorder_fulfilled_units, r.backorder_avg_delay_days, r.backorder_p95_delay_days))


def run_case(name, graph, demand, **des_kwargs):
    print("=" * 70)
    print(name, "| demand =", demand)
    k = static(graph, demand)
    print("  [STATIC] takt=%ss  deliverable=%s/day (basis=%s)  diagnostic_capacity=%s/day  fill=%s%%  VA=%ss" %
          (round(k.takt_time_sec, 2), k.theoretical_daily_capacity, k.capacity_basis,
           k.unconstrained_daily_capacity, round(k.takt_attainment_pct, 2), round(k.total_va_sec, 2)))
    for p in k.product_capacity:
        if p.product_name == "__default__":  # 未建产品族时的占位品种，主指标已含需求满足率
            continue
        print("    品种 %-10s 需求=%s 可交付=%s 满足率=%s%% 缺口=%s 卡点=%s" %
              (p.product_name, p.daily_demand, p.attainable, p.fill_rate_pct, p.gap,
               "、".join(p.binding_labels) or "无"))
    for c in k.bottleneck_constraints:
        print("    瓶颈 %-10s 产能=%s 满载需求=%s 负荷=%s%% 品种=%s" %
              (c.label, c.capacity_per_day, c.required_per_day, c.utilization_pct, "、".join(c.products)))
    for p in k.process_metrics:
        print("    %-10s cap=%s/day effCT=%ss load=%s%% bom=%s" %
              (p.label, p.daily_capacity, round(p.effective_cycle_sec, 2),
               round(p.load_ratio_pct, 2), p.bom_multiplier))
    try:
        r = des(graph, demand, **des_kwargs)
        print("  [DES] throughput=%s/day  shipments=%s/day  service_level=%s%%" %
              (round(r.avg_daily_throughput, 2), round(r.customer_daily_shipments, 2),
               round(r.service_level_pct, 2)))
        print_backorder(r)
    except Exception as e:  # noqa: BLE001
        print("  [DES] error:", type(e).__name__, e)


if __name__ == "__main__":
    # 用例 A：单线基准
    gA = {"nodes": [sup("s", "供应商"), inv("i1", "原料仓", 0), proc("p1", "P1-冲压", 60),
                    inv("i2", "在制品", 240), proc("p2", "P2-焊接", 60), inv("i3", "成品仓", 0), cust("c", "客户")],
          "edges": [edge("e1", "s", "i1"), edge("e2", "i1", "p1"), edge("e3", "p1", "i2"),
                    edge("e4", "i2", "p2"), edge("e5", "p2", "i3"), edge("e6", "i3", "c")]}
    run_case("Case A 单线基准", gA, 240)

    # 用例 B：并行分流
    gB = {"nodes": [sup("s", "供应商"), inv("i1", "原料仓", 0), proc("p0", "P0-下料", 30),
                    proc("b1", "B1-左线", 60), proc("b2", "B2-右线", 60),
                    proc("p3", "P3-总装", 30), inv("i3", "成品仓", 0), cust("c", "客户")],
          "edges": [edge("e1", "s", "i1"), edge("e2", "i1", "p0"),
                    edge("e3", "p0", "b1"), edge("e4", "p0", "b2"),
                    edge("e5", "b1", "p3"), edge("e6", "b2", "p3"),
                    edge("e7", "p3", "i3"), edge("e8", "i3", "c")]}
    run_case("Case B 并行分流", gB, 960)

    # 用例 C：BOM 2:1 合流（壳体×2 + 阀体×1 → 装配）
    gC = {"nodes": [sup("s1", "壳体供应商"), inv("i_shell", "壳体仓", 0), proc("p1", "P1-壳体", 60),
                    sup("s2", "阀体供应商"), inv("i_body", "阀体仓", 0), proc("p2", "P2-阀体", 60),
                    {"id": "p3", "type": "assembly_process", "position": {"x": 0, "y": 0},
                     "data": {"label": "P3-装配", "productName": "P3-装配", "isValueAdding": True,
                              "cycleTimeSec": 100, "changeoverTimeSec": 0, "batchSize": 1,
                              "transferQuantity": 1, "bomMultiplier": 1, "machines": 1,
                              "operators": 0, "uptimePct": 100, "yieldPct": 100,
                              "availabilityBasis": "processing_time", "exitStrategy": "first_free"}},
                    inv("i_fg", "成品仓", 0), cust("c", "客户")],
          "edges": [edge("e1", "s1", "i_shell"), edge("e2", "i_shell", "p1"),
                    edge("e3", "p1", "p3", bom=2.0),
                    edge("e4", "s2", "i_body"), edge("e5", "i_body", "p2"),
                    edge("e6", "p2", "p3", bom=1.0),
                    edge("e7", "p3", "i_fg"), edge("e8", "i_fg", "c")]}
    run_case("Case C BOM 2:1 合流", gC, 200)

    # 用例 G：欠交生命周期（产能 144/天 vs 需求 400/天），欠交补交开启 vs 缺货丢单对照
    gG = {"nodes": [sup("s", "供应商"), inv("i1", "原料仓", 0), proc("p1", "P1-冲压", 200),
                    inv("i2", "在制品", 0), proc("p2", "P2-焊接", 200), inv("i3", "成品仓", 0), cust("c", "客户")],
          "edges": [edge("e1", "s", "i1"), edge("e2", "i1", "p1"), edge("e3", "p1", "i2"),
                    edge("e4", "i2", "p2"), edge("e5", "p2", "i3"), edge("e6", "i3", "c")]}
    run_case("Case G 欠交生命周期（欠交补交开启）", gG, 400, sim_days=12, warmup=2)
    run_case("Case G 欠交生命周期（缺货丢单对照）", gG, 400, sim_days=12, warmup=2, enable_backorder=False)
