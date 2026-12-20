"""P1-1 回归：扰动必须绑定到指定目标节点，而不是一律作用于全局。

覆盖：
- supplier_outage / transport_delay 只影响目标供应商（或流经目标节点的供应商）；
- 未指定目标时保持兼容（作用于全部供应商），并在结果标签中显式标注；
- machine_breakdown 指向非工序节点、demand_surge 指向非客户节点、目标节点不存在 → 报错；
- API 层把上述错误转成 400。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.resilience_engine import validate_disruption_target
from backend.schemas import DisruptionSpec, SimulationConfigIn, VsmGraph
from backend.sim_engine import run_discrete_simulation

AVAIL = 28800.0
DEMAND = 400.0


@pytest.fixture()
def client(tmp_path: Path):
    os.environ["VSMTOOL_DB_PATH"] = str(tmp_path / "test_p1_1.db")
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def sup(nid: str, label: str) -> dict:
    # 每家供应商日交付 200 件（两条支路合计 400 件/天），使供料成为约束，
    # 这样"只断一家"与"全部断供"才会在产出上拉开差距。
    return {
        "id": nid,
        "type": "supplier",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "deliveryFrequencyDays": 1, "batchSize": 200, "reliabilityPct": 100},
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


def cust(nid: str, label: str) -> dict:
    return {"id": nid, "type": "customer", "position": {"x": 0, "y": 0}, "data": {"label": label, "dailyDemand": 0}}


def edge(eid: str, s: str, t: str) -> dict:
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": {"flowKind": "push"}}


def two_supplier_graph() -> dict:
    """两条并行供料支路（各 240 件/天）汇入同一后段（480 件/天），需求 400 件/天。"""
    return {
        "nodes": [
            sup("supA", "供应商A"),
            inv("invA", "A 原料仓"),
            proc("p1", "支路1", 120.0),
            sup("supB", "供应商B"),
            inv("invB", "B 原料仓"),
            proc("p2", "支路2", 120.0),
            inv("invM", "合流仓"),
            proc("p3", "总装", 60.0),
            inv("invFG", "成品仓"),
            cust("cust", "客户"),
            inv("invX", "孤立仓"),  # 未连入物料流，用于验证非法目标
        ],
        "edges": [
            edge("e1", "supA", "invA"),
            edge("e2", "invA", "p1"),
            edge("e3", "p1", "invM"),
            edge("e4", "supB", "invB"),
            edge("e5", "invB", "p2"),
            edge("e6", "p2", "invM"),
            edge("e7", "invM", "p3"),
            edge("e8", "p3", "invFG"),
            edge("e9", "invFG", "cust"),
        ],
    }


def run_des(disruption: DisruptionSpec | None = None, sim_days: float = 20.0, warmup: float = 3.0):
    cfg = SimulationConfigIn(
        sim_days=sim_days,
        warmup_days=warmup,
        replications=1,
        base_seed=42,
        ct_cv=0.0,
        mttr_min=20.0,
        enable_breakdowns=False,
        enable_rework=False,
    )
    return run_discrete_simulation(
        graph=VsmGraph.model_validate(two_supplier_graph()),
        customer_demand_per_day=DEMAND,
        available_time_sec_per_day=AVAIL,
        config=cfg,
        disruption=disruption,
    )


def outage(target: str, dtype: str = "supplier_outage") -> DisruptionSpec:
    return DisruptionSpec(
        disruption_type=dtype,  # type: ignore[arg-type]
        target_node_id=target,
        start_day=4.0,
        duration_days=6.0,
        severity=1.0,
    )


def test_supplier_outage_only_hits_target_supplier():
    base = run_des()
    only_a = run_des(outage("supA"))
    only_b = run_des(outage("supB"))
    all_suppliers = run_des(outage(""))

    assert all_suppliers.avg_daily_throughput < only_a.avg_daily_throughput < base.avg_daily_throughput
    assert all_suppliers.avg_daily_throughput < only_b.avg_daily_throughput < base.avg_daily_throughput
    # 两条支路对称，只断一家时产出应基本一致
    assert only_a.avg_daily_throughput == pytest.approx(only_b.avg_daily_throughput, abs=1.0)


def test_transport_delay_only_hits_target_supplier():
    base = run_des()
    only_a = run_des(outage("supA", dtype="transport_delay"))
    all_suppliers = run_des(outage("", dtype="transport_delay"))

    assert all_suppliers.avg_daily_throughput < only_a.avg_daily_throughput < base.avg_daily_throughput


def test_downstream_node_target_scopes_to_upstream_suppliers():
    """目标为下游节点时，只影响流经该节点的供应商；本图两条支路都流经成品仓。"""
    via_fg = run_des(outage("invFG"))
    all_suppliers = run_des(outage(""))
    assert via_fg.avg_daily_throughput == pytest.approx(all_suppliers.avg_daily_throughput, abs=1.0)


def test_invalid_targets_are_rejected():
    graph = VsmGraph.model_validate(two_supplier_graph())

    # 设备故障必须指向工序节点
    with pytest.raises(ValueError):
        validate_disruption_target(graph, outage("invM", dtype="machine_breakdown"))
    # 需求突增必须指向客户节点
    with pytest.raises(ValueError):
        validate_disruption_target(graph, outage("p1", dtype="demand_surge"))
    # 目标节点不存在
    with pytest.raises(ValueError):
        validate_disruption_target(graph, outage("no-such-node"))
    # 目标节点存在但不在任何供应商的补货路径上
    with pytest.raises(ValueError):
        validate_disruption_target(graph, outage("invX"))

    # 合法目标与空目标（兼容）不报错
    validate_disruption_target(graph, outage("supA"))
    validate_disruption_target(graph, outage(""))
    validate_disruption_target(graph, outage("p3", dtype="machine_breakdown"))
    validate_disruption_target(graph, outage("cust", dtype="demand_surge"))

    # 引擎层同样拒绝（防止绕过 API 校验）
    with pytest.raises(ValueError):
        run_des(outage("invM", dtype="machine_breakdown"))
    with pytest.raises(ValueError):
        run_des(outage("invX"))


def _make_alt(client: TestClient) -> str:
    proj = client.post(
        "/api/projects",
        json={"name": "P1-1 双供应商", "customer_demand_per_day": DEMAND, "available_time_sec_per_day": AVAIL},
    )
    assert proj.status_code == 201, proj.text
    proj_id = proj.json()["id"]
    alt = client.post(
        f"/api/projects/{proj_id}/alternatives",
        json={"name": "双支路方案", "is_main": True, "graph": two_supplier_graph()},
    )
    assert alt.status_code == 201, alt.text
    return alt.json()["id"]


def test_api_binds_target_and_labels_scope(client: TestClient):
    alt_id = _make_alt(client)

    def post(target: str, dtype: str = "supplier_outage"):
        return client.post(
            f"/api/alternatives/{alt_id}/resilience",
            json={
                "name": f"{dtype}-{target or 'all'}",
                "disruption": {
                    "disruption_type": dtype,
                    "target_node_id": target,
                    "start_day": 4.0,
                    "duration_days": 6.0,
                    "severity": 1.0,
                },
                "sim_days": 20.0,
                "warmup_days": 2.0,
                "replications": 1,
                "base_seed": 42,
            },
        )

    r_scoped = post("supA")
    assert r_scoped.status_code == 201, r_scoped.text
    assert r_scoped.json()["result"]["target_node_label"] == "供应商A"

    r_all = post("")
    assert r_all.status_code == 201, r_all.text
    assert r_all.json()["result"]["target_node_label"] == "全部供应商（未指定）"
    # 指定单家供应商的冲击应小于全部供应商断供
    assert r_scoped.json()["result"]["disrupted_daily_throughput"] > r_all.json()["result"]["disrupted_daily_throughput"]

    assert post("invM", dtype="machine_breakdown").status_code == 400
    assert post("p1", dtype="demand_surge").status_code == 400
    assert post("no-such-node").status_code == 400
    assert post("invX").status_code == 400
