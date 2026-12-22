"""P2 回归：韧性分析接入欠交生命周期。

- 韧性请求新增 `enable_backorder`（默认开启），透传给基线与受扰仿真；
- 结果新增 `backorder_mode`、基线/受扰最终交付率、受扰欠交峰值与期末欠交、欠交清零天数；
- 恢复曲线新增基线/受扰每日末欠交；
- 评分公式不变（仍用 OTD 降幅），但欠交清零会拉长 TTR —— 属口径变化的预期结果。
"""

from __future__ import annotations

import pytest

from backend.resilience_engine import run_resilience_analysis
from backend.schemas import DisruptionSpec, ResilienceCompareRequest, ResilienceRequest, VsmGraph

AVAIL = 28800.0
DEMAND = 400.0


def sup(nid: str, label: str) -> dict:
    return {
        "id": nid,
        "type": "supplier",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "deliveryFrequencyDays": 1, "batchSize": 400, "reliabilityPct": 100},
    }


def inv(nid: str, label: str) -> dict:
    return {
        "id": nid,
        "type": "inventory",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "productName": label, "quantity": 0, "delayTimeSec": 0},
    }


def proc(nid: str, label: str, ct: float) -> dict:
    return {
        "id": nid,
        "type": "process",
        "position": {"x": 0, "y": 0},
        "data": {
            "label": label,
            "productName": label,
            "isValueAdding": True,
            "cycleTimeSec": ct,
            "changeoverTimeSec": 0,
            "batchSize": 1,
            "transferQuantity": 1,
            "bomMultiplier": 1.0,
            "machines": 1,
            "operators": 0,
            "uptimePct": 100,
            "yieldPct": 100,
            "availabilityBasis": "processing_time",
            "exitStrategy": "first_free",
        },
    }


def cust(nid: str = "cust") -> dict:
    return {"id": nid, "type": "customer", "position": {"x": 0, "y": 0}, "data": {"label": "客户", "dailyDemand": 0}}


def edge(eid: str, s: str, t: str) -> dict:
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": {"flowKind": "push"}}


def line_graph(ct: float) -> dict:
    """单线：ct=60s 产能 480/天，ct=200s 产能 144/天。"""
    return {
        "nodes": [
            sup("supA", "供应商A"),
            inv("invA", "原料仓"),
            proc("p1", "加工", ct),
            inv("invFG", "成品仓"),
            cust(),
        ],
        "edges": [
            edge("e1", "supA", "invA"),
            edge("e2", "invA", "p1"),
            edge("e3", "p1", "invFG"),
            edge("e4", "invFG", "cust"),
        ],
    }


def request(*, enable_backorder: bool = True, sim_days: float = 30.0) -> ResilienceRequest:
    return ResilienceRequest(
        name="P2 欠交",
        disruption=DisruptionSpec(
            disruption_type="machine_breakdown",  # type: ignore[arg-type]
            target_node_id="p1",
            start_day=4.0,
            duration_days=3.0,
            severity=1.0,
        ),
        sim_days=sim_days,
        warmup_days=2.0,
        replications=1,
        base_seed=42,
        ct_cv=0.0,
        enable_breakdowns=False,
        enable_rework=False,
        enable_backorder=enable_backorder,
    )


def run(ct: float, *, enable_backorder: bool = True, sim_days: float = 30.0):
    return run_resilience_analysis(
        graph=VsmGraph.model_validate(line_graph(ct)),
        customer_demand_per_day=DEMAND,
        available_time_sec_per_day=AVAIL,
        request=request(enable_backorder=enable_backorder, sim_days=sim_days),
    )


def test_disruption_builds_backlog_and_clears():
    """产能充足但停机 3 天：受扰欠交出现峰值，恢复后清零；清零前按期指标低于最终交付率。"""
    res = run(60.0)
    assert res.backorder_mode == "backorder"
    assert res.disrupted_backorder_peak_units > 0.0
    assert res.disrupted_backorder_end_units == 0.0
    assert res.backorder_clear_day is not None
    assert res.backorder_clear_day > 0.0
    assert res.disrupted_final_delivery_rate_pct == pytest.approx(100.0, abs=0.5)
    assert res.disrupted_on_time_delivery_pct < res.disrupted_final_delivery_rate_pct
    bo_series = [p.disrupted_backorder_units for p in res.recovery_series]
    assert all(v is not None for v in bo_series)
    assert max(v or 0.0 for v in bo_series) > 0.0
    assert (bo_series[-1] or 0.0) == 0.0


def test_disabled_switch_keeps_lost_sales_semantics():
    """关闭开关：回到「缺货即丢单」，无欠交、最终交付率 = 按期满足率、清零天数为 0。"""
    res = run(60.0, enable_backorder=False)
    assert res.backorder_mode == "lost_sales"
    assert res.disrupted_backorder_peak_units == 0.0
    assert res.disrupted_backorder_end_units == 0.0
    assert res.backorder_clear_day == 0.0
    assert res.disrupted_final_delivery_rate_pct == pytest.approx(res.disrupted_service_level_pct, abs=0.01)


def test_backlog_not_cleared_within_sim_reports_none():
    """长期产能不足：欠交只增不减，清零天数为 None（未清零）。"""
    res = run(200.0)
    assert res.backorder_mode == "backorder"
    assert res.disrupted_backorder_end_units > 0.0
    assert res.backorder_clear_day is None


def test_request_flags_default_to_enabled():
    """韧性请求与策略对比请求的欠交开关默认开启。"""
    disruption = DisruptionSpec(disruption_type="supplier_outage", target_node_id="supA")  # type: ignore[arg-type]
    assert ResilienceRequest(name="x", disruption=disruption).enable_backorder is True
    assert ResilienceCompareRequest(disruption=disruption).enable_backorder is True


def test_stored_resilience_without_backorder_mode_is_legacy():
    """P2 之前保存的韧性结果缺少 backorder_mode：读取时标记为 legacy。"""
    from backend.routes import _load_stored_resilience_result

    raw = run(60.0).model_dump()
    assert raw["backorder_mode"] == "backorder"

    raw.pop("backorder_mode")
    raw.pop("disrupted_final_delivery_rate_pct")
    loaded = _load_stored_resilience_result(raw)
    assert loaded.backorder_mode == "legacy"
    assert loaded.disrupted_final_delivery_rate_pct is None
