"""P2 回归：欠交订单（backorder）生命周期。

锁定口径（用户拍板）：
- `enable_backorder` 默认开启；关闭即回到「缺货即丢单」模型，数值与历史逐位一致；
- 缺货需求进入按品种 FIFO 的欠交队列，成品到货优先补交（先冲抵该品种最早的欠交，再入缓冲）；
- 按期定义不变：补交默认不计按期；仅当客户节点配置 `leadTimeThresholdHours` 且客户等待
  （原需求时刻 → 补交时刻）≤ 阈值时计入按期；未配置阈值（填充率口径）时补交一律不计按期；
- 新增最终交付率 =（按期 + 补交）/ 全部需求事件，以及期末 / 峰值 / 平均欠交、补交件数与补交延迟。
"""

from __future__ import annotations

import pytest

from backend.schemas import DisruptionSpec, ProductOut, SimulationConfigIn, VsmGraph
from backend.sim_cache import SIM_ENGINE_VERSION, build_sim_fingerprint
from backend.sim_engine import run_discrete_simulation

AVAIL = 28800.0
DEMAND = 400.0


def sup(nid: str, label: str, batch: float = 400) -> dict:
    return {
        "id": nid,
        "type": "supplier",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "deliveryFrequencyDays": 1, "batchSize": batch, "reliabilityPct": 100},
    }


def inv(nid: str, label: str, qty: float = 0, products: list[str] | None = None) -> dict:
    data: dict = {"label": label, "productName": ", ".join(products) if products else label, "quantity": qty, "delayTimeSec": 0}
    if products:
        # 限制该缓冲只承接指定品种（否则供应商按全局混流比例投料）
        data["productEntries"] = [{"productName": p, "quantity": 0} for p in products]
    return {"id": nid, "type": "inventory", "position": {"x": 0, "y": 0}, "data": data}


def proc(nid: str, label: str, ct: float, products: list[str] | None = None) -> dict:
    data: dict = {
        "label": label,
        "productName": ", ".join(products) if products else label,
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
    }
    if products:
        data["productEntries"] = [{"productName": p, "cycleTimeSec": ct, "yieldPct": 100} for p in products]
    return {"id": nid, "type": "process", "position": {"x": 0, "y": 0}, "data": data}


def cust(nid: str = "cust", threshold_hours: float | None = None) -> dict:
    data: dict = {"label": "客户", "dailyDemand": 0}
    if threshold_hours is not None:
        data["leadTimeThresholdHours"] = threshold_hours
    return {"id": nid, "type": "customer", "position": {"x": 0, "y": 0}, "data": data}


def edge(eid: str, s: str, t: str) -> dict:
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": {"flowKind": "push"}}


def line_graph(ct: float = 200.0, threshold_hours: float | None = None) -> dict:
    """单线：供应商 → 原料仓 → 加工(ct) → 成品仓 → 客户。ct=60s 产能 480/天，ct=200s 产能 144/天。"""
    return {
        "nodes": [
            sup("supA", "供应商A"),
            inv("invA", "原料仓"),
            proc("p1", "加工", ct),
            inv("invFG", "成品仓"),
            cust("cust", threshold_hours),
        ],
        "edges": [
            edge("e1", "supA", "invA"),
            edge("e2", "invA", "p1"),
            edge("e3", "p1", "invFG"),
            edge("e4", "invFG", "cust"),
        ],
    }


def two_line_graph() -> dict:
    """两条专用支路共用成品仓：A 支路产能 144/天、需求 380；B 支路产能 480/天、需求 20。"""
    return {
        "nodes": [
            sup("sa", "供应商A", 400),
            inv("ia", "A原料", products=["A"]),
            proc("pa", "PA-专用", 200.0, ["A"]),
            sup("sb", "供应商B", 30),
            inv("ib", "B原料", products=["B"]),
            proc("pb", "PB-专用", 60.0, ["B"]),
            inv("fg", "成品仓"),
            cust(),
        ],
        "edges": [
            edge("e1", "sa", "ia"),
            edge("e2", "ia", "pa"),
            edge("e3", "pa", "fg"),
            edge("e4", "sb", "ib"),
            edge("e5", "ib", "pb"),
            edge("e6", "pb", "fg"),
            edge("e7", "fg", "cust"),
        ],
    }


def products(a: float, b: float) -> list[ProductOut]:
    total = a + b
    return [
        ProductOut(id="pa", project_id="x", name="A", sku_code="A", daily_demand=a, mix_ratio=a / total),
        ProductOut(id="pb", project_id="x", name="B", sku_code="B", daily_demand=b, mix_ratio=b / total),
    ]


def run(
    graph: dict,
    demand: float = DEMAND,
    prods: list[ProductOut] | None = None,
    *,
    enable_backorder: bool = True,
    sim_days: float = 12.0,
    disruption: DisruptionSpec | None = None,
):
    cfg = SimulationConfigIn(
        sim_days=sim_days,
        warmup_days=2.0,
        replications=1,
        base_seed=42,
        ct_cv=0.0,
        mttr_min=20.0,
        enable_breakdowns=False,
        enable_rework=False,
        enable_backorder=enable_backorder,
    )
    return run_discrete_simulation(
        graph=VsmGraph.model_validate(graph),
        customer_demand_per_day=demand,
        available_time_sec_per_day=AVAIL,
        config=cfg,
        products=prods,
        disruption=disruption,
    )


def test_no_backorder_when_capacity_is_sufficient():
    """产能充足（480/天 ≥ 需求 400/天）：全程无欠交，最终交付率 = 按期满足率 = 100%。"""
    r = run(line_graph(ct=60.0))
    assert r.backorder_mode == "backorder"
    assert r.service_level_pct == pytest.approx(100.0, abs=0.5)
    assert r.final_delivery_rate_pct == pytest.approx(100.0, abs=0.5)
    assert r.backorder_end_units == 0.0
    assert r.backorder_peak_units == 0.0
    assert r.backorder_avg_units == 0.0
    assert r.backorder_fulfilled_units == 0.0
    assert all((d.backorder_units or 0.0) == 0.0 for d in r.daily_series)


def test_chronic_shortage_builds_backlog_and_final_rate_matches_capacity():
    """长期产能不足（144/天 vs 需求 400/天）：欠交累积，最终交付率≈产能/需求，按期满足率趋近 0。"""
    r = run(line_graph(ct=200.0))
    assert r.backorder_mode == "backorder"
    # 统计期 10 天：需求 4000 件，产出≈1440 件
    assert r.final_delivery_rate_pct == pytest.approx(36.0, abs=3.0)
    assert r.service_level_pct < 5.0
    assert r.on_time_delivery_pct < 5.0
    assert r.backorder_fulfilled_units == pytest.approx(1440.0, abs=80.0)
    assert r.backorder_end_units == pytest.approx(2560.0, abs=150.0)
    assert r.backorder_peak_units == pytest.approx(r.backorder_end_units, abs=1.0)
    assert 0.0 < r.backorder_avg_delay_days <= r.backorder_p95_delay_days
    # 客户实发量含补交，与产出同量级
    assert r.customer_daily_shipments == pytest.approx(r.avg_daily_throughput, rel=0.05)


def test_backlog_series_is_monotonic_and_ends_at_end_units():
    """每日末欠交曲线：预热期为 0，其后单调不减，末日等于期末欠交。"""
    r = run(line_graph(ct=200.0))
    series = [d.backorder_units or 0.0 for d in r.daily_series]
    assert len(series) == 12
    assert series[0] == 0.0 and series[1] == 0.0
    assert all(b >= a for a, b in zip(series, series[1:]))
    assert series[-1] == pytest.approx(r.backorder_end_units, abs=0.5)


def test_disabled_switch_reproduces_lost_sales_model():
    """关闭开关：回到「缺货即丢单」，无欠交，最终交付率 = 按期满足率。"""
    r = run(line_graph(ct=200.0), enable_backorder=False)
    assert r.backorder_mode == "lost_sales"
    assert r.service_level_pct == pytest.approx(36.0, abs=3.0)
    assert r.final_delivery_rate_pct == pytest.approx(r.service_level_pct, abs=0.01)
    assert r.backorder_end_units == 0.0
    assert r.backorder_fulfilled_units == 0.0
    assert all((d.backorder_units or 0.0) == 0.0 for d in r.daily_series)


def test_threshold_basis_counts_backorder_only_within_threshold():
    """阈值口径：客户等待 ≤ 阈值的补交计入按期；阈值极小则一律不计。"""
    loose = run(line_graph(ct=200.0, threshold_hours=10000.0))
    assert loose.on_time_delivery_basis == "lead_time_threshold"
    assert loose.on_time_delivery_pct == pytest.approx(loose.final_delivery_rate_pct, abs=1.0)
    assert loose.on_time_delivery_pct > loose.service_level_pct + 20.0

    tight = run(line_graph(ct=200.0, threshold_hours=0.01))
    assert tight.on_time_delivery_basis == "lead_time_threshold"
    assert tight.on_time_delivery_pct == pytest.approx(0.0, abs=0.5)


def test_backorder_is_kept_per_product():
    """欠交按品种隔离：A 长期欠交时，B 的到货不会被 A 的欠交占用，B 仍 100% 按期交付。"""
    r = run(two_line_graph(), prods=products(380.0, 20.0))
    by_name = {m.product_name: m for m in r.product_metrics}
    assert by_name["A"].final_delivery_rate_pct == pytest.approx(144.0 / 380.0 * 100.0, abs=4.0)
    assert by_name["A"].backorder_end_units > 0.0
    assert by_name["B"].final_delivery_rate_pct == pytest.approx(100.0, abs=0.5)
    assert by_name["B"].service_level_pct == pytest.approx(100.0, abs=0.5)
    assert by_name["B"].backorder_end_units == 0.0


def test_backlog_clears_after_disruption():
    """产能充足但遭遇设备停机：停机期欠交累积，恢复后欠交清零、最终交付率回到 100%。"""
    disruption = DisruptionSpec(
        disruption_type="machine_breakdown",  # type: ignore[arg-type]
        target_node_id="p1",
        start_day=4.0,
        duration_days=3.0,
        severity=1.0,
    )
    r = run(line_graph(ct=60.0), sim_days=40.0, disruption=disruption)
    assert r.backorder_peak_units > 0.0
    assert r.backorder_end_units == 0.0
    assert r.final_delivery_rate_pct == pytest.approx(100.0, abs=0.5)
    assert r.service_level_pct < 100.0
    series = [d.backorder_units or 0.0 for d in r.daily_series]
    assert max(series) > 0.0 and series[-1] == 0.0


def test_same_seed_is_reproducible():
    """同种子两次运行结果一致（欠交队列不引入额外随机性）。"""
    first = run(line_graph(ct=200.0))
    second = run(line_graph(ct=200.0))
    assert first.backorder_end_units == second.backorder_end_units
    assert first.backorder_avg_delay_days == second.backorder_avg_delay_days
    assert first.service_level_pct == second.service_level_pct


def test_fingerprint_and_engine_version_change_with_switch():
    """开关变化必须改变仿真指纹（不复用旧缓存），且引擎版本已递增。"""
    assert SIM_ENGINE_VERSION == "v1.3.1-sweep-boundary-audit-fix"
    graph = VsmGraph.model_validate(line_graph())
    on = build_sim_fingerprint(graph, DEMAND, AVAIL, SimulationConfigIn(enable_backorder=True))
    off = build_sim_fingerprint(graph, DEMAND, AVAIL, SimulationConfigIn(enable_backorder=False))
    assert on != off


def test_stored_result_without_backorder_mode_is_marked_legacy():
    """P2 之前保存的仿真记录缺少 backorder_mode：读取时标记为 legacy，新指标为空。"""
    from backend.routes import _load_stored_sim_result

    raw = run(line_graph(ct=60.0), sim_days=5.0).model_dump()
    assert raw["backorder_mode"] == "backorder"
    assert raw["final_delivery_rate_pct"] is not None

    for key in (
        "backorder_mode",
        "final_delivery_rate_pct",
        "backorder_end_units",
        "backorder_peak_units",
        "backorder_avg_units",
        "backorder_fulfilled_units",
        "backorder_avg_delay_days",
        "backorder_p95_delay_days",
    ):
        raw.pop(key)
    loaded = _load_stored_sim_result(raw)
    assert loaded.backorder_mode == "legacy"
    assert loaded.final_delivery_rate_pct is None
    assert loaded.backorder_end_units is None
    assert loaded.backorder_avg_delay_days is None
