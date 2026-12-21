"""P1-4 回归：交付达成率（OTD）口径修正。

修复前的问题：
- `on_time_delivery_pct` 在配置 `leadTimeThresholdHours` 时只统计「已交付样本」的前置期，
  缺货需求不进分母，导致缺货越严重 OTD 反而虚高；
- 未配置阈值时静默回退为平均服务水平，调用方无法区分口径。

修复后的口径：
- 分母 = 统计期内全部客户需求事件（含缺货）；
- 分子 = 按期交付事件数：阈值口径下需「满足且前置期 ≤ 阈值」，填充率口径下满足即按期；
- `on_time_delivery_basis` 显式标注 lead_time_threshold / fill_rate / no_demand；
- `service_level_pct`（即时满足率）语义与数值保持不变；
- 韧性评分的「交付保持度」改用 OTD 降幅（由 SERVICE_RETENTION_METRIC 常量控制，便于回退）。

本文件固定关闭欠交模型（`enable_backorder=False`），验证「缺货即丢单」模型下的 OTD 口径；
P2 欠交模型（默认开启）下的 OTD / 最终交付率口径见 `tests/test_p2_backorder.py`。
"""

from __future__ import annotations

import pytest

from backend.resilience_engine import SERVICE_RETENTION_METRIC, run_resilience_analysis
from backend.schemas import (
    DisruptionSpec,
    ProductOut,
    ResilienceRequest,
    SimulationConfigIn,
    VsmGraph,
)
from backend.sim_engine import run_discrete_simulation

AVAIL = 28800.0
DEMAND = 400.0


def sup(nid: str, label: str) -> dict:
    return {
        "id": nid,
        "type": "supplier",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "deliveryFrequencyDays": 1, "batchSize": 400, "reliabilityPct": 100},
    }


def inv(nid: str, label: str, qty: float = 0) -> dict:
    return {
        "id": nid,
        "type": "inventory",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "productName": label, "quantity": qty, "delayTimeSec": 0},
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


def cust(nid: str, label: str, threshold_hours: float | None = None) -> dict:
    data: dict = {"label": label, "dailyDemand": 0}
    if threshold_hours is not None:
        data["leadTimeThresholdHours"] = threshold_hours
    return {"id": nid, "type": "customer", "position": {"x": 0, "y": 0}, "data": data}


def edge(eid: str, s: str, t: str) -> dict:
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": {"flowKind": "push"}}


def line_graph(ct: float = 60.0, threshold_hours: float | None = None) -> dict:
    """单线：供应商 → 原料仓 → 加工(ct) → 成品仓 → 客户。ct=60s 产能 480/天，ct=200s 产能 144/天。"""
    return {
        "nodes": [
            sup("supA", "供应商A"),
            inv("invA", "原料仓"),
            proc("p1", "加工", ct),
            inv("invFG", "成品仓"),
            cust("cust", "客户", threshold_hours),
        ],
        "edges": [
            edge("e1", "supA", "invA"),
            edge("e2", "invA", "p1"),
            edge("e3", "p1", "invFG"),
            edge("e4", "invFG", "cust"),
        ],
    }


def run(graph: dict, demand: float = DEMAND, products: list[ProductOut] | None = None):
    cfg = SimulationConfigIn(
        sim_days=12.0,
        warmup_days=2.0,
        replications=1,
        base_seed=42,
        ct_cv=0.0,
        mttr_min=20.0,
        enable_breakdowns=False,
        enable_rework=False,
        # 锁定「缺货即丢单」口径；欠交模型下的 OTD 口径见 test_p2_backorder.py
        enable_backorder=False,
    )
    return run_discrete_simulation(
        graph=VsmGraph.model_validate(graph),
        customer_demand_per_day=demand,
        available_time_sec_per_day=AVAIL,
        config=cfg,
        products=products,
    )


def test_fill_rate_basis_without_threshold():
    """未配置阈值：OTD 走填充率口径，与即时满足率一致（缺货仍进分母）。"""
    r = run(line_graph(ct=200.0))
    assert r.on_time_delivery_basis == "fill_rate"
    assert r.service_level_pct < 100.0  # 产能 144/天 < 需求 400/天，必然缺货
    assert r.on_time_delivery_pct == pytest.approx(r.service_level_pct, abs=0.5)
    assert r.on_time_delivery_pct < 100.0


def test_threshold_basis_penalizes_late_deliveries():
    """配置极小阈值：已交付但超期的需求不再计入分子，OTD 明显低于服务水平。"""
    r = run(line_graph(ct=200.0, threshold_hours=0.01))
    assert r.on_time_delivery_basis == "lead_time_threshold"
    assert r.on_time_delivery_pct < r.service_level_pct
    assert r.on_time_delivery_pct == pytest.approx(0.0, abs=1e-6)


def test_stockouts_stay_in_denominator_under_threshold():
    """阈值宽松（全部已交付都按期）但存在缺货：OTD 仍低于 100%，证明分母含缺货。"""
    r = run(line_graph(ct=200.0, threshold_hours=10000.0))
    assert r.on_time_delivery_basis == "lead_time_threshold"
    assert r.service_level_pct < 100.0
    assert r.on_time_delivery_pct < 100.0
    assert r.on_time_delivery_pct == pytest.approx(r.service_level_pct, abs=0.5)


def test_no_stockouts_otd_equals_service_level():
    """产能充足且阈值宽松：OTD = 服务水平 = 100%。"""
    r = run(line_graph(ct=60.0, threshold_hours=10000.0))
    assert r.service_level_pct == pytest.approx(100.0, abs=0.5)
    assert r.on_time_delivery_pct == pytest.approx(r.service_level_pct, abs=0.5)


def test_no_demand_basis_is_explicit():
    """统计期内没有客户需求事件时显式标注 no_demand，不再静默回退。"""
    r = run({"nodes": [sup("supA", "供应商A")], "edges": []})
    assert r.on_time_delivery_basis == "no_demand"
    assert r.on_time_delivery_pct == pytest.approx(100.0)


def test_product_metrics_use_demand_denominator():
    """多产品明细同样改为「按期事件 / 全部需求事件」，缺货进分母。"""
    products = [
        ProductOut(id="pa", project_id="p", name="产品A", sku_code="A", daily_demand=200.0, mix_ratio=1.0),
        ProductOut(id="pb", project_id="p", name="产品B", sku_code="B", daily_demand=200.0, mix_ratio=1.0),
    ]
    r = run(line_graph(ct=200.0, threshold_hours=0.01), products=products)
    assert len(r.product_metrics) == 2
    for pm in r.product_metrics:
        assert pm.on_time_delivery_pct <= pm.service_level_pct + 1e-6
        assert pm.on_time_delivery_pct == pytest.approx(0.0, abs=1e-6)


def test_resilience_retention_uses_otd():
    """韧性评分的交付保持度改用 OTD 降幅，并同时暴露服务水平与 OTD 两套字段。"""
    assert SERVICE_RETENTION_METRIC == "on_time_delivery"

    graph = VsmGraph.model_validate(line_graph(ct=120.0, threshold_hours=0.01))
    req = ResilienceRequest(
        name="P1-4 OTD",
        disruption=DisruptionSpec(
            disruption_type="supplier_outage",  # type: ignore[arg-type]
            target_node_id="supA",
            start_day=4.0,
            duration_days=4.0,
            severity=1.0,
        ),
        sim_days=12.0,
        warmup_days=2.0,
        replications=1,
        base_seed=42,
        ct_cv=0.0,
        enable_breakdowns=False,
        enable_rework=False,
        enable_backorder=False,
    )
    res = run_resilience_analysis(
        graph=graph,
        customer_demand_per_day=DEMAND,
        available_time_sec_per_day=AVAIL,
        request=req,
    )

    assert res.on_time_delivery_basis == "lead_time_threshold"
    assert res.baseline_on_time_delivery_pct == pytest.approx(0.0, abs=1e-6)
    assert res.on_time_delivery_drop_pct >= 0.0
    # 服务水平字段保持原语义
    assert 0.0 <= res.baseline_service_level_pct <= 100.0
    assert 0.0 <= res.disrupted_service_level_pct <= 100.0
    # 评分明细首项改为交付达成率保持度
    assert res.score_breakdown
    assert res.score_breakdown[0].name == "交付达成率保持度"
