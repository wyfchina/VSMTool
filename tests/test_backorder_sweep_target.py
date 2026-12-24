"""补交口径推荐目标回归：宽限期队列口径 + 欠交完成率门槛 + 与即时满足率 / OTD 联合判定。

锁定口径（用户拍板）：
- 需求批次归属：按原需求发生时刻归属、品种内 FIFO 冲抵；预热期缺货不入队，统计期初欠交恒为 0；
- 期末欠交处理：宽限期队列口径——只统计发生时刻 ≤ 统计期末 − 补交宽限期的需求事件，
  队列内到期末仍未清的欠交计入未达成；宽限期为 0 时与现有最终交付率逐位一致；
- 最低补交完成条件：欠交完成率 = 期内补交完成 ÷ 期内欠交发生 ≥ 门槛，不达标的扫描点不进推荐区间；
- 判定关系：补交口径目标与即时满足率目标、OTD 目标同时满足（AND）才算达标；
- 新目标为可选字段，未给出时行为与既有口径完全一致；关闭欠交模型时启用该目标直接报错。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app import create_app
from backend.factory_physics import run_wip_sweep_experiment
from backend.schemas import (
    DisruptionSpec,
    SimulationConfigIn,
    VsmGraph,
    WipSweepRequest,
    validate_wip_sweep_backorder_target,
)
from backend.sim_engine import run_discrete_simulation

AVAIL = 28800.0


# --------------------------------------------------------------------------- 图与配置构造


def _edge(eid: str, src: str, tgt: str) -> dict[str, Any]:
    return {"id": eid, "source": src, "target": tgt, "type": "vsmEdge", "data": {"flowKind": "push"}}


def _supplier(nid: str = "supA", label: str = "供应商A", batch: float = 400.0) -> dict[str, Any]:
    return {
        "id": nid,
        "type": "supplier",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "deliveryFrequencyDays": 1, "batchSize": batch, "reliabilityPct": 100},
    }


def _inventory(nid: str, label: str, qty: float = 0.0) -> dict[str, Any]:
    return {
        "id": nid,
        "type": "inventory",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "productName": label, "quantity": qty, "delayTimeSec": 0},
    }


def _process(nid: str, label: str, ct: float) -> dict[str, Any]:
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


def _customer(nid: str = "cust") -> dict[str, Any]:
    return {
        "id": nid,
        "type": "customer",
        "position": {"x": 0, "y": 0},
        "data": {"label": "客户", "dailyDemand": 0.0},
    }


def _single_process_line(ct: float) -> VsmGraph:
    """供应商 → 原料仓 → 单工序 → 成品仓 → 客户（引擎口径用）。"""
    return VsmGraph.model_validate(
        {
            "nodes": [
                _supplier(),
                _inventory("invA", "原料仓"),
                _process("p1", "加工", ct),
                _inventory("invFG", "成品仓"),
                _customer(),
            ],
            "edges": [
                _edge("e1", "supA", "invA"),
                _edge("e2", "invA", "p1"),
                _edge("e3", "p1", "invFG"),
                _edge("e4", "invFG", "cust"),
            ],
        }
    )


def _serial_line(cts: list[float]) -> VsmGraph:
    """供应商 → 工序 → 中间缓冲 → … → 末工序 → 客户（扫描判定用）。"""
    nodes: list[dict[str, Any]] = [_supplier(batch=100.0)]
    edges: list[dict[str, Any]] = []
    prev = "supA"
    for i, ct in enumerate(cts, start=1):
        pid = f"p{i}"
        nodes.append(_process(pid, pid, ct))
        edges.append(_edge(f"e-{prev}-{pid}", prev, pid))
        prev = pid
        if i < len(cts):
            bid = f"b{i}"
            nodes.append(_inventory(bid, bid))
            edges.append(_edge(f"e-{pid}-{bid}", pid, bid))
            prev = bid
    nodes.append(_customer())
    edges.append(_edge("e-last-cust", prev, "cust"))
    return VsmGraph.model_validate({"nodes": nodes, "edges": edges})


def _cfg(
    sim_days: float = 12.0,
    warmup_days: float = 2.0,
    replications: int = 1,
    enable_backorder: bool = True,
) -> SimulationConfigIn:
    return SimulationConfigIn(
        sim_days=sim_days,
        warmup_days=warmup_days,
        replications=replications,
        base_seed=42,
        ct_cv=0.0,
        mttr_min=20.0,
        enable_breakdowns=False,
        enable_rework=False,
        enable_backorder=enable_backorder,
    )


def _run_engine(
    ct: float,
    *,
    grace: float = 0.0,
    backorder: bool = True,
    disruption: DisruptionSpec | None = None,
    demand: float = 400.0,
):
    return run_discrete_simulation(
        graph=_single_process_line(ct),
        customer_demand_per_day=demand,
        available_time_sec_per_day=AVAIL,
        config=_cfg(enable_backorder=backorder),
        disruption=disruption,
        backorder_grace_days=grace,
    )


def _sweep(
    graph: VsmGraph,
    demand: float,
    points: list[int],
    *,
    target: float | None = None,
    grace: float = 3.0,
    min_clear: float = 80.0,
    sim_days: float = 10.0,
    warmup_days: float = 2.0,
    replications: int = 3,
):
    return run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=demand,
        available_time_sec_per_day=AVAIL,
        config=_cfg(sim_days=sim_days, warmup_days=warmup_days, replications=replications),
        target_service_level_pct=95.0,
        target_final_delivery_rate_pct=target,
        backorder_grace_days=grace,
        min_backorder_clear_rate_pct=min_clear,
        wip_points=points,
    )


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_vsm.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


# --------------------------------------------------------------------------- 引擎口径


def test_grace_zero_reproduces_final_delivery_rate():
    """宽限期为 0 时，队列口径与现有最终交付率逐位一致（欠交模型开 / 关都一样）。"""
    for backorder in (True, False):
        chronic = _run_engine(200.0, grace=0.0, backorder=backorder)
        assert chronic.final_delivery_rate_cohort_pct == chronic.final_delivery_rate_pct
        assert chronic.backorder_grace_days == 0.0

    enough = _run_engine(60.0, grace=0.0)
    assert enough.final_delivery_rate_cohort_pct == enough.final_delivery_rate_pct == 100.0
    assert enough.backorder_created_units == 0.0


def test_backorder_units_accounting_is_consistent():
    """欠交发生 = 补交完成 + 期末未清（各复制均值）。"""
    r = _run_engine(200.0, grace=2.0)
    assert r.backorder_created_units == pytest.approx(4000.0, abs=40.0)
    assert r.backorder_fulfilled_units == pytest.approx(1440.0, abs=80.0)
    assert r.backorder_end_units == pytest.approx(2560.0, abs=80.0)
    assert r.backorder_created_units == pytest.approx(
        r.backorder_fulfilled_units + r.backorder_end_units, abs=0.5
    )


def test_cohort_counts_open_cohort_backorders_as_not_delivered():
    """长期产能不足：队列内到期末仍未清的欠交计入未达成（不是只按期末欠交总量取小）。"""
    r = _run_engine(200.0, grace=2.0)
    # 统计期 10 天、需求 400 件/天；产出约 144 件/天 → 10 天产出约 1440 件
    # 队列只统计前 8 天（3200 件需求）：已交付 ≈ 1440，队列内未清 ≈ 1760 → 45%
    assert r.final_delivery_rate_cohort_pct == pytest.approx(1440.0 / 3200.0 * 100.0, abs=1.0)
    assert r.final_delivery_rate_pct == pytest.approx(1440.0 / 4000.0 * 100.0, abs=1.0)
    assert r.final_delivery_rate_cohort_pct > r.final_delivery_rate_pct
    assert r.backorder_grace_days == 2.0


def test_cohort_excludes_tail_demand_that_cannot_be_cleared():
    """窗口末端停机：末端欠交本来就没有补交机会，不应计入队列口径的未达成。"""
    outage = DisruptionSpec(
        disruption_type="machine_breakdown",
        target_node_id="p1",
        start_day=10.5,
        duration_days=3.0,
        severity=1.0,
    )
    base = _run_engine(60.0, grace=0.0, disruption=outage)
    cohort = _run_engine(60.0, grace=2.0, disruption=outage)

    assert base.final_delivery_rate_pct == pytest.approx(85.0, abs=1.0)
    assert base.final_delivery_rate_cohort_pct == base.final_delivery_rate_pct
    assert cohort.final_delivery_rate_cohort_pct == pytest.approx(100.0, abs=0.5)
    assert cohort.final_delivery_rate_pct == pytest.approx(base.final_delivery_rate_pct, abs=0.01)
    # 欠交发生 / 补交 / 期末未清本身不随宽限期变化
    assert cohort.backorder_created_units == base.backorder_created_units
    assert cohort.backorder_end_units == base.backorder_end_units


def test_lost_sales_cohort_equals_immediate_fill():
    """关闭欠交模型：没有补交，队列口径等于即时满足率。"""
    r = _run_engine(200.0, grace=2.0, backorder=False)
    assert r.backorder_created_units == 0.0
    assert r.final_delivery_rate_cohort_pct == r.final_delivery_rate_pct
    assert r.final_delivery_rate_cohort_pct == pytest.approx(r.service_level_pct, abs=0.01)


# --------------------------------------------------------------------------- 扫描判定


def test_sweep_default_behaviour_is_unchanged_without_target():
    """不启用新目标：推荐区间与既有口径一致，回执里三个新字段为空。"""
    res = _sweep(_serial_line([360.0] * 5), 60.0, [1, 3, 10, 60])
    rec = res.recommendation
    assert rec.target_achievable is True
    assert rec.wip_cap_low == 10
    assert rec.target_final_delivery_rate_pct is None
    assert rec.backorder_grace_days is None
    assert rec.min_backorder_clear_rate_pct is None
    for p in res.points:
        assert p.backorder_incomplete is False
        assert p.backorder_clear_rate_pct is not None
        assert p.final_delivery_rate_cohort_pct == p.final_delivery_rate_pct  # 宽限期按 0 传引擎
    assert not any("宽限期" in n for n in res.notes)


def test_sweep_clear_rate_gate_excludes_points_from_recommendation():
    """队列目标达标但欠交完成率不足的点不进推荐区间（门槛单独起作用）。"""
    graph = _serial_line([360.0] * 5)
    # 把即时满足率目标放到 0，只让「补交口径目标 + 欠交完成率门槛」决定推荐下限
    no_gate = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=60.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(sim_days=10.0, warmup_days=2.0, replications=3),
        target_service_level_pct=0.0,
        target_final_delivery_rate_pct=99.0,
        backorder_grace_days=2.0,
        min_backorder_clear_rate_pct=0.0,
        wip_points=[1, 3, 10, 60],
    )
    gated = run_wip_sweep_experiment(
        graph=graph,
        customer_demand_per_day=60.0,
        available_time_sec_per_day=AVAIL,
        config=_cfg(sim_days=10.0, warmup_days=2.0, replications=3),
        target_service_level_pct=0.0,
        target_final_delivery_rate_pct=99.0,
        backorder_grace_days=2.0,
        min_backorder_clear_rate_pct=80.0,
        wip_points=[1, 3, 10, 60],
    )

    by_cap = {p.wip_cap: p for p in gated.points}
    # 上限 3：队列口径达成率已达标，但欠交完成率不足 80% → 排除
    assert by_cap[3].final_delivery_rate_cohort_pct >= 99.0
    assert by_cap[3].backorder_clear_rate_pct < 80.0
    assert by_cap[3].backorder_incomplete is True
    assert by_cap[3].backorder_clear_rate_pct == pytest.approx(
        by_cap[3].backorder_fulfilled_units / by_cap[3].backorder_created_units * 100.0, abs=0.01
    )
    # 无欠交的点记 100%
    assert by_cap[10].backorder_created_units == 0.0
    assert by_cap[10].backorder_clear_rate_pct == 100.0
    assert by_cap[10].backorder_incomplete is False

    assert no_gate.recommendation.wip_cap_low == 3
    assert gated.recommendation.wip_cap_low == 10


def test_sweep_joint_and_property_holds_for_every_point():
    """联合判定：推荐下限 = 按扫描顺序第一个同时满足即时满足率、队列目标、完成率门槛的点。"""
    res = _sweep(_serial_line([360.0] * 5), 70.0, [1, 3, 10, 60], target=99.0, grace=2.0, sim_days=12.0)
    rec = res.recommendation

    def meets(p) -> bool:
        return (
            not p.stalled
            and not p.backorder_incomplete
            and p.service_level_pct >= 95.0 - 1e-9
            and p.final_delivery_rate_cohort_pct is not None
            and p.final_delivery_rate_cohort_pct >= 99.0 - 1e-9
        )

    qualifiers = [p.wip_cap for p in res.points if meets(p)]
    assert qualifiers == [10, 60]
    assert rec.target_achievable is True
    assert rec.wip_cap_low == qualifiers[0]
    assert rec.target_final_delivery_rate_pct == 99.0
    assert rec.backorder_grace_days == 2.0
    assert rec.min_backorder_clear_rate_pct == 80.0
    assert any("宽限期" in n for n in res.notes)
    assert any("欠交完成率" in n for n in res.notes)


def test_sweep_all_points_incomplete_is_unachievable():
    """全部扫描点欠交完成率不足：不可达标，原因是欠交未清而不是产能不足。"""
    res = _sweep(_serial_line([360.0] * 5), 70.0, [1, 2], target=95.0, grace=2.0, sim_days=12.0)
    rec = res.recommendation
    assert all(p.backorder_incomplete for p in res.points)
    assert rec.target_achievable is False
    assert rec.wip_cap_low is None and rec.wip_cap_high is None
    assert rec.reason is not None
    assert rec.reason.startswith("所有扫描点")
    assert "欠交完成率" in rec.reason


# --------------------------------------------------------------------------- 共享校验


def test_shared_validation_messages():
    """REST / MCP / 引擎共用同一条校验：关闭欠交模型、或宽限期不小于统计窗口时报错。"""
    off = _cfg(enable_backorder=False)
    with pytest.raises(ValueError, match="enable_backorder"):
        validate_wip_sweep_backorder_target(off, 95.0, 3.0)

    narrow = _cfg(sim_days=6.0, warmup_days=3.0)
    with pytest.raises(ValueError, match="补交宽限期"):
        validate_wip_sweep_backorder_target(narrow, 95.0, 3.0)
    validate_wip_sweep_backorder_target(narrow, 95.0, 2.5)

    # 未启用目标时一律放行（不看欠交模型与宽限期）
    validate_wip_sweep_backorder_target(off, None, 99.0)

    # 引擎入口同样拦截
    with pytest.raises(ValueError, match="enable_backorder"):
        run_wip_sweep_experiment(
            graph=_serial_line([360.0] * 5),
            customer_demand_per_day=60.0,
            available_time_sec_per_day=AVAIL,
            config=off,
            target_service_level_pct=95.0,
            target_final_delivery_rate_pct=95.0,
            backorder_grace_days=3.0,
            min_backorder_clear_rate_pct=80.0,
            wip_points=[2, 8],
        )


def test_request_schema_bounds():
    """字段范围由 Schema 拦截（与 REST / MCP 同一套模型）。"""
    with pytest.raises(ValidationError):
        WipSweepRequest(target_final_delivery_rate_pct=100.5)
    with pytest.raises(ValidationError):
        WipSweepRequest(backorder_grace_days=-0.5)
    with pytest.raises(ValidationError):
        WipSweepRequest(min_backorder_clear_rate_pct=101.0)
    req = WipSweepRequest()
    assert req.target_final_delivery_rate_pct is None
    assert req.backorder_grace_days == 3.0
    assert req.min_backorder_clear_rate_pct == 80.0


# --------------------------------------------------------------------------- REST


def _first_alt_id(client: TestClient) -> int:
    projects = client.get("/api/projects").json()
    return projects[0]["alternatives"][0]["id"]


def _wait_job(client: TestClient, job_id: str, timeout_sec: float = 120.0) -> dict[str, Any]:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        cur = client.get(f"/api/wip-sweep-jobs/{job_id}").json()
        if cur["status"] in {"completed", "failed", "cancelled"}:
            return cur
        time.sleep(0.05)
    raise AssertionError("扫描作业超时")


def test_rest_rejects_backorder_target_without_backorder_model(client: TestClient):
    alt_id = _first_alt_id(client)
    body = {
        "target_service_level_pct": 95.0,
        "target_final_delivery_rate_pct": 95.0,
        "wip_points": [2, 8],
        "sim_config": {"sim_days": 6, "warmup_days": 1, "replications": 1, "enable_backorder": False},
    }
    r = client.post(f"/api/alternatives/{alt_id}/wip-sweep/jobs", json=body)
    assert r.status_code == 400, r.text
    assert "enable_backorder" in r.json()["detail"]


def test_rest_rejects_grace_not_smaller_than_window(client: TestClient):
    alt_id = _first_alt_id(client)
    body = {
        "target_service_level_pct": 95.0,
        "target_final_delivery_rate_pct": 95.0,
        "backorder_grace_days": 5.0,
        "wip_points": [2, 8],
        "sim_config": {"sim_days": 6, "warmup_days": 1, "replications": 1},
    }
    r = client.post(f"/api/alternatives/{alt_id}/wip-sweep/jobs", json=body)
    assert r.status_code == 400, r.text
    assert "补交宽限期" in r.json()["detail"]


def test_rest_job_echoes_backorder_target(client: TestClient):
    alt_id = _first_alt_id(client)
    base_cfg = {"sim_days": 6, "warmup_days": 1, "replications": 2, "base_seed": 42}

    started = client.post(
        f"/api/alternatives/{alt_id}/wip-sweep/jobs",
        json={
            "target_service_level_pct": 90.0,
            "target_final_delivery_rate_pct": 90.0,
            "backorder_grace_days": 1.0,
            "wip_points": [2, 8],
            "sim_config": base_cfg,
        },
    )
    assert started.status_code == 202, started.text
    job = _wait_job(client, started.json()["job_id"])
    assert job["status"] == "completed", job
    result = job["result"]
    rec = result["recommendation"]
    assert rec["target_final_delivery_rate_pct"] == 90.0
    assert rec["backorder_grace_days"] == 1.0
    assert rec["min_backorder_clear_rate_pct"] == 80.0
    for p in result["points"]:
        assert p["final_delivery_rate_cohort_pct"] is not None
        assert p["backorder_clear_rate_pct"] is not None
        if p["backorder_incomplete"]:
            assert p["backorder_clear_rate_pct"] < 80.0
        else:
            assert p["backorder_clear_rate_pct"] >= 80.0

    # 不启用目标：回执为空，行为与既有口径一致
    started = client.post(
        f"/api/alternatives/{alt_id}/wip-sweep/jobs",
        json={"target_service_level_pct": 90.0, "wip_points": [2, 8], "sim_config": base_cfg},
    )
    assert started.status_code == 202, started.text
    job = _wait_job(client, started.json()["job_id"])
    assert job["status"] == "completed", job
    rec = job["result"]["recommendation"]
    assert rec["target_final_delivery_rate_pct"] is None
    assert rec["backorder_grace_days"] is None
    assert rec["min_backorder_clear_rate_pct"] is None
    assert all(p["backorder_incomplete"] is False for p in job["result"]["points"])
