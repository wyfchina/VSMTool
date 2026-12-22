"""黄金案例回归测试：锁定 VSMTool 静态 KPI 与 DES 的正确计算口径。

对应文档：C:\\AI\\GPT\\VSMTool\\docs\\VSMTool-业务黄金案例-2026-12-20.md

- 用例 A：单线基准，主指标为按当前需求结构的可交付量（封顶于需求）。
- 用例 B：并行分流，可交付量与设备理论总产能同为 960。
- 用例 C：BOM 2:1 合流，静态倍率按支路施加、DES 按 BOM 消耗。
"""
import pytest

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
    return calculate_vsm_kpis(VsmGraph.model_validate(graph), customer_demand_per_day=demand,
                              available_time_sec_per_day=AVAIL)


def des(graph, demand, sim_days=30, warmup=5):
    cfg = SimulationConfigIn(sim_days=sim_days, warmup_days=warmup, replications=1, base_seed=42,
                             ct_cv=0.0, mttr_min=20.0, enable_breakdowns=False, enable_rework=False)
    return run_discrete_simulation(VsmGraph.model_validate(graph), customer_demand_per_day=demand,
                                   available_time_sec_per_day=AVAIL, config=cfg)


def graph_a():
    return {"nodes": [sup("s", "供应商"), inv("i1", "原料仓", 0), proc("p1", "P1", 60),
                      inv("i2", "在制品", 240), proc("p2", "P2", 60), inv("i3", "成品仓", 0), cust("c", "客户")],
            "edges": [edge("e1", "s", "i1"), edge("e2", "i1", "p1"), edge("e3", "p1", "i2"),
                      edge("e4", "i2", "p2"), edge("e5", "p2", "i3"), edge("e6", "i3", "c")]}


def graph_b():
    return {"nodes": [sup("s", "供应商"), inv("i1", "原料仓", 0), proc("p0", "P0", 30),
                      proc("b1", "B1", 60), proc("b2", "B2", 60),
                      proc("p3", "P3", 30), inv("i3", "成品仓", 0), cust("c", "客户")],
            "edges": [edge("e1", "s", "i1"), edge("e2", "i1", "p0"),
                      edge("e3", "p0", "b1"), edge("e4", "p0", "b2"),
                      edge("e5", "b1", "p3"), edge("e6", "b2", "p3"),
                      edge("e7", "p3", "i3"), edge("e8", "i3", "c")]}


def graph_c():
    return {"nodes": [sup("s1", "壳体供应商"), inv("i_shell", "壳体仓", 0), proc("p1", "壳体", 60),
                      sup("s2", "阀体供应商"), inv("i_body", "阀体仓", 0), proc("p2", "阀体", 60),
                      {"id": "p3", "type": "assembly_process", "position": {"x": 0, "y": 0},
                       "data": {"label": "装配", "productName": "装配", "isValueAdding": True,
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


def test_case_a_baseline():
    k = static(graph_a(), 240)
    assert k.takt_time_sec == pytest.approx(120.0)
    assert k.total_va_sec == pytest.approx(120.0)
    assert k.total_nva_sec == pytest.approx(28800.0)
    assert k.total_lead_time_sec == pytest.approx(28920.0)
    assert k.va_ratio_pct == pytest.approx(0.415, abs=0.01)
    # 主指标：按当前需求结构的可交付量（封顶于需求 240）；设备理论总产能 480 仅作诊断
    assert k.capacity_basis == "demand_constrained"
    assert k.theoretical_daily_capacity == pytest.approx(240.0)
    assert k.unconstrained_daily_capacity == pytest.approx(480.0)
    by_label = {p.label: p for p in k.process_metrics}
    assert by_label["P1"].load_ratio_pct == pytest.approx(50.0)
    assert by_label["P2"].load_ratio_pct == pytest.approx(50.0)


def test_case_b_parallel_system_capacity():
    k = static(graph_b(), 960)
    # 设备理论总产能 min(P0=960, B1+B2=960, P3=960) = 960 件/天；需求 960 可全额满足
    assert k.capacity_basis == "demand_constrained"
    assert k.theoretical_daily_capacity == pytest.approx(960.0)
    assert k.unconstrained_daily_capacity == pytest.approx(960.0)
    by_label = {p.label: p for p in k.process_metrics}
    # 每条支路各承担一半需求 480 件/天，负荷应为 100%
    assert by_label["B1"].load_ratio_pct == pytest.approx(100.0, abs=0.5)
    assert by_label["B2"].load_ratio_pct == pytest.approx(100.0, abs=0.5)


def test_case_c_bom_merge_semantics():
    k = static(graph_c(), 200)
    by_label = {p.label: p for p in k.process_metrics}
    # 壳体 ×2、阀体 ×1；阀体不应被装配倍率放大
    assert by_label["壳体"].bom_multiplier == pytest.approx(2.0)
    assert by_label["阀体"].bom_multiplier == pytest.approx(1.0)
    assert by_label["壳体"].load_ratio_pct == pytest.approx(83.33, abs=0.5)
    assert by_label["阀体"].load_ratio_pct == pytest.approx(41.67, abs=0.5)
    # 主指标封顶于需求 200；设备理论总产能 240（BOM 折算后各工序最小值）仅作诊断
    assert k.capacity_basis == "demand_constrained"
    assert k.theoretical_daily_capacity == pytest.approx(200.0)
    assert k.unconstrained_daily_capacity == pytest.approx(240.0)
    # DES 应按 2:1 消耗壳体，工序产出受壳体约束为 240 件/天，客户实发量贴合需求 200
    r = des(graph_c(), 200)
    assert r.avg_daily_throughput == pytest.approx(240.0, abs=5.0)
    assert r.customer_daily_shipments == pytest.approx(200.0, abs=10.0)
