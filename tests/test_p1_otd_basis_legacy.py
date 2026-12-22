"""P1-5 回归：历史/导入结果的交付达成率口径标记。

口径修复（P1-4）之前落库的仿真结果与韧性结果没有 ``on_time_delivery_basis`` 字段，
模型校验会默认填成 ``fill_rate``，前端据此标注会把旧口径结果标成新口径。
这里验证：字段缺失时显式标记为 ``legacy``，字段存在时原样保留。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db import get_session_factory
from backend.models import ResilienceScenario, SimulationRun

AVAIL = 28800.0
DEMAND = 400.0
ALT_NAME = "单线方案"

SIM_PAYLOAD = {
    "sim_days": 8.0,
    "warmup_days": 1.0,
    "replications": 1,
    "base_seed": 7,
    "ct_cv": 0.0,
    "enable_breakdowns": False,
    "enable_rework": False,
}


@pytest.fixture()
def client(tmp_path: Path):
    os.environ["VSMTOOL_DB_PATH"] = str(tmp_path / "test_p1_5.db")
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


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


def cust(nid: str, label: str) -> dict:
    return {"id": nid, "type": "customer", "position": {"x": 0, "y": 0}, "data": {"label": label, "dailyDemand": 0}}


def edge(eid: str, s: str, t: str) -> dict:
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": {"flowKind": "push"}}


def line_graph() -> dict:
    return {
        "nodes": [
            sup("supA", "供应商A"),
            inv("invA", "原料仓"),
            proc("p1", "加工", 60.0),
            inv("invFG", "成品仓"),
            cust("cust", "客户"),
        ],
        "edges": [
            edge("e1", "supA", "invA"),
            edge("e2", "invA", "p1"),
            edge("e3", "p1", "invFG"),
            edge("e4", "invFG", "cust"),
        ],
    }


def _seed_project(client: TestClient) -> tuple[str, str]:
    proj = client.post(
        "/api/projects",
        json={"name": "P1-5 口径标记", "customer_demand_per_day": DEMAND, "available_time_sec_per_day": AVAIL},
    )
    assert proj.status_code == 201, proj.text
    proj_id = proj.json()["id"]
    alt = client.post(
        f"/api/projects/{proj_id}/alternatives",
        json={"name": ALT_NAME, "is_main": True, "graph": line_graph()},
    )
    assert alt.status_code == 201, alt.text
    return proj_id, alt.json()["id"]


def _run_sim(client: TestClient, alt_id: str) -> dict:
    sim = client.post(f"/api/alternatives/{alt_id}/simulate", json=SIM_PAYLOAD)
    assert sim.status_code == 201, sim.text
    return sim.json()


def _strip_basis_from_run(run_id: str) -> None:
    """把落库结果改回口径修复之前的形态：结果 JSON 里没有 on_time_delivery_basis 字段。"""
    with get_session_factory()() as db:
        run = db.get(SimulationRun, run_id)
        assert run is not None
        raw = json.loads(run.result_json)
        raw.pop("on_time_delivery_basis", None)
        run.result_json = json.dumps(raw, ensure_ascii=False)
        db.commit()


def test_stored_run_without_basis_is_marked_legacy(client: TestClient):
    _, alt_id = _seed_project(client)
    run = _run_sim(client, alt_id)
    assert run["result"]["on_time_delivery_basis"] != "legacy"

    _strip_basis_from_run(run["id"])

    got = client.get(f"/api/simulations/{run['id']}")
    assert got.status_code == 200, got.text
    assert got.json()["result"]["on_time_delivery_basis"] == "legacy"

    listed = client.get(f"/api/alternatives/{alt_id}/simulations")
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["result"]["on_time_delivery_basis"] == "legacy"


def test_stored_run_with_basis_keeps_real_basis(client: TestClient):
    _, alt_id = _seed_project(client)
    run = _run_sim(client, alt_id)
    basis = run["result"]["on_time_delivery_basis"]
    assert basis in {"fill_rate", "lead_time_threshold", "no_demand"}

    got = client.get(f"/api/simulations/{run['id']}")
    assert got.status_code == 200, got.text
    assert got.json()["result"]["on_time_delivery_basis"] == basis


def test_imported_run_without_basis_is_marked_legacy(client: TestClient):
    proj_id, alt_id = _seed_project(client)
    _run_sim(client, alt_id)

    bundle = client.get(f"/api/projects/{proj_id}/export").json()
    alt_item = next(a for a in bundle["alternatives"] if a.get("name") == ALT_NAME)
    alt_item["simulations"][0]["result"].pop("on_time_delivery_basis", None)

    imported = client.post("/api/projects/import", json=bundle)
    assert imported.status_code == 201, imported.text
    new_alt_id = next(a["id"] for a in imported.json()["alternatives"] if a.get("name") == ALT_NAME)

    runs = client.get(f"/api/alternatives/{new_alt_id}/simulations")
    assert runs.status_code == 200, runs.text
    assert runs.json()[0]["result"]["on_time_delivery_basis"] == "legacy"


def test_stored_resilience_scenario_without_basis_is_marked_legacy(client: TestClient):
    _, alt_id = _seed_project(client)
    created = client.post(
        f"/api/alternatives/{alt_id}/resilience",
        json={
            "name": "断供情景",
            "disruption": {
                "disruption_type": "supplier_outage",
                "target_node_id": "supA",
                "start_day": 3.0,
                "duration_days": 2.0,
                "severity": 1.0,
            },
            **SIM_PAYLOAD,
        },
    )
    assert created.status_code == 201, created.text
    scenario_id = created.json()["id"]
    assert created.json()["result"]["on_time_delivery_basis"] != "legacy"

    with get_session_factory()() as db:
        sc = db.get(ResilienceScenario, scenario_id)
        assert sc is not None
        raw = json.loads(sc.result_json)
        raw["result"].pop("on_time_delivery_basis", None)
        sc.result_json = json.dumps(raw, ensure_ascii=False)
        db.commit()

    listed = client.get(f"/api/alternatives/{alt_id}/resilience")
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["result"]["on_time_delivery_basis"] == "legacy"
