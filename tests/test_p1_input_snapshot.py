"""B 档可追溯性回归：历史结果必须能回答"本结果基于哪一版输入"。

覆盖：
- 仿真/韧性情景落库时绑定输入快照（按方案 + input_hash 去重），历史列表返回快照摘要；
- 快照详情包含可复算的全部输入（图谱 / 产品 / 班次 / 需求 / 工时 / 配置）；
- 改图后旧结果被标记为"基于旧输入"（graph_changed），新结果不受影响；
- 按当时输入重跑不依赖当前画布：改图后重跑仍复现原结果；
- 无快照的历史记录拒绝重跑；孤立快照按保留条数清理；老库启动时自动补列/建表。
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app import create_app
from backend.db import get_session_factory, init_db
from backend.input_snapshot import prune_orphan_snapshots
from backend.models import InputSnapshot, SimulationRun

CFG = {"sim_days": 5, "warmup_days": 1, "replications": 1, "base_seed": 42}
RESILIENCE = {
    "name": "供应商中断",
    "disruption": {
        "disruption_type": "supplier_outage",
        "target_node_id": "",
        "start_day": 2.0,
        "duration_days": 2.0,
        "severity": 1.0,
    },
    "sim_days": 5,
    "warmup_days": 1,
    "replications": 1,
    "base_seed": 42,
}


@pytest.fixture()
def client(tmp_path: Path):
    os.environ["VSMTOOL_DB_PATH"] = str(tmp_path / "test_b1.db")
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def _project(client: TestClient) -> tuple[str, str]:
    proj = client.post("/api/projects/template/simvsm-example")
    assert proj.status_code == 201, proj.text
    body = proj.json()
    return body["id"], body["alternatives"][0]["id"]


def _simulate(client: TestClient, alt_id: str, cfg: dict | None = None) -> dict:
    r = client.post(f"/api/alternatives/{alt_id}/simulate", json=cfg or CFG)
    assert r.status_code == 201, r.text
    return r.json()


def _bump_cycle_time(client: TestClient, alt_id: str, delta: float = 1.0) -> None:
    """改当前画布：把第一个带 cycleTimeSec 的工序节拍加 delta。"""
    graph = client.get(f"/api/alternatives/{alt_id}").json()["graph"]
    for node in graph["nodes"]:
        data = node.get("data") or {}
        if "cycleTimeSec" in data:
            data["cycleTimeSec"] = float(data["cycleTimeSec"]) + delta
            break
    else:
        raise AssertionError("模板图谱中应至少存在一个带 cycleTimeSec 的工序节点")
    r = client.put(f"/api/alternatives/{alt_id}", json={"graph": graph})
    assert r.status_code == 200, r.text


def test_run_exposes_snapshot_and_snapshot_detail(client: TestClient):
    _proj_id, alt_id = _project(client)
    run = _simulate(client, alt_id)

    snap = run["snapshot"]
    assert snap is not None
    assert snap["node_count"] > 0
    assert snap["edge_count"] > 0
    assert snap["graph_changed"] is False

    detail = client.get(f"/api/input-snapshots/{snap['id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["input_hash"] == snap["input_hash"]
    assert body["graph_hash"] == snap["graph_hash"]
    assert len(body["graph"]["nodes"]) == snap["node_count"]
    assert len(body["graph"]["edges"]) == snap["edge_count"]
    assert body["config"]["sim_days"] == CFG["sim_days"]
    assert body["graph_changed"] is False

    current = client.get(f"/api/alternatives/{alt_id}").json()["graph"]
    assert [n["id"] for n in body["graph"]["nodes"]] == [n["id"] for n in current["nodes"]]


def test_identical_inputs_share_one_snapshot(client: TestClient):
    _proj_id, alt_id = _project(client)
    first = _simulate(client, alt_id)
    second = _simulate(client, alt_id)
    assert first["snapshot"]["id"] == second["snapshot"]["id"]

    with get_session_factory()() as db:
        rows = db.scalars(
            select(InputSnapshot).where(InputSnapshot.alternative_id == alt_id)
        ).all()
    assert len(rows) == 1

    # 改仿真配置属于新输入 → 新快照
    third = _simulate(client, alt_id, {**CFG, "sim_days": 6})
    assert third["snapshot"]["id"] != first["snapshot"]["id"]


def test_graph_change_marks_old_result(client: TestClient):
    _proj_id, alt_id = _project(client)
    old = _simulate(client, alt_id)
    _bump_cycle_time(client, alt_id)
    new = _simulate(client, alt_id)
    assert new["snapshot"]["id"] != old["snapshot"]["id"]

    runs = client.get(f"/api/alternatives/{alt_id}/simulations").json()
    by_id = {r["id"]: r for r in runs}
    assert by_id[old["id"]]["snapshot"]["graph_changed"] is True
    assert by_id[new["id"]]["snapshot"]["graph_changed"] is False

    detail = client.get(f"/api/input-snapshots/{old['snapshot']['id']}").json()
    assert detail["graph_changed"] is True


def test_rerun_reproduces_snapshot_inputs_after_canvas_changed(client: TestClient):
    _proj_id, alt_id = _project(client)
    original = _simulate(client, alt_id)
    _bump_cycle_time(client, alt_id, delta=600.0)

    rerun = client.post(f"/api/simulations/{original['id']}/rerun")
    assert rerun.status_code == 201, rerun.text
    body = rerun.json()
    assert body["snapshot"]["id"] == original["snapshot"]["id"]
    assert body["snapshot"]["graph_changed"] is True
    # 同一输入 + 同一种子 → 结果可复算
    assert body["result"] == original["result"]

    # 重跑不读取当前画布：按当前画布新跑的结果应与原结果不同
    current = _simulate(client, alt_id)
    assert current["result"]["avg_daily_throughput"] != original["result"]["avg_daily_throughput"]


def test_rerun_without_snapshot_is_rejected(client: TestClient):
    _proj_id, alt_id = _project(client)
    run = _simulate(client, alt_id)
    with get_session_factory()() as db:
        row = db.get(SimulationRun, run["id"])
        assert row is not None
        row.snapshot_id = None
        db.commit()

    r = client.post(f"/api/simulations/{run['id']}/rerun")
    assert r.status_code == 400
    assert "快照" in r.json()["detail"]

    runs = client.get(f"/api/alternatives/{alt_id}/simulations").json()
    assert next(x for x in runs if x["id"] == run["id"])["snapshot"] is None


def test_resilience_scenario_snapshot_and_rerun(client: TestClient):
    _proj_id, alt_id = _project(client)
    r = client.post(f"/api/alternatives/{alt_id}/resilience", json=RESILIENCE)
    assert r.status_code == 201, r.text
    sc = r.json()
    assert sc["snapshot"] is not None
    assert sc["snapshot"]["graph_changed"] is False

    _bump_cycle_time(client, alt_id, delta=600.0)
    listed = client.get(f"/api/alternatives/{alt_id}/resilience").json()
    assert next(x for x in listed if x["id"] == sc["id"])["snapshot"]["graph_changed"] is True

    rerun = client.post(f"/api/resilience/{sc['id']}/rerun")
    assert rerun.status_code == 201, rerun.text
    body = rerun.json()
    assert body["snapshot"]["id"] == sc["snapshot"]["id"]
    assert body["result"] == sc["result"]
    assert body["name"].endswith("（按快照重跑）")


def test_prune_orphan_snapshots_keeps_referenced(client: TestClient):
    _proj_id, alt_id = _project(client)
    run = _simulate(client, alt_id)
    referenced_id = run["snapshot"]["id"]

    base = datetime.now(timezone.utc)
    with get_session_factory()() as db:
        for i in range(25):
            db.add(
                InputSnapshot(
                    alternative_id=alt_id,
                    input_hash=f"orphan-{i:02d}",
                    graph_hash=f"graph-{i:02d}",
                    graph_json='{"nodes":[],"edges":[]}',
                    products_json="[]",
                    shift_calendars_json="{}",
                    config_json="{}",
                    created_at=base + timedelta(seconds=i + 1),
                )
            )
        db.commit()
        removed = prune_orphan_snapshots(db, alt_id, keep=5)
        db.commit()
        remaining = {
            snap.id
            for snap in db.scalars(
                select(InputSnapshot).where(InputSnapshot.alternative_id == alt_id)
            ).all()
        }

    # 25 条孤立快照中保留最新 5 条，其余 20 条被清理；仍被仿真记录引用的快照必须保留
    assert removed == 20
    assert referenced_id in remaining
    assert len(remaining) == 6


def test_legacy_database_gets_snapshot_columns(tmp_path: Path):
    db_file = tmp_path / "legacy_b.db"
    conn = sqlite3.connect(db_file)
    conn.execute(
        "CREATE TABLE simulation_runs (id VARCHAR(36) PRIMARY KEY, alternative_id VARCHAR(36) NOT NULL, "
        "status VARCHAR(32) NOT NULL, config_json TEXT NOT NULL, result_json TEXT NOT NULL, "
        "created_at DATETIME NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE resilience_scenarios (id VARCHAR(36) PRIMARY KEY, alternative_id VARCHAR(36) NOT NULL, "
        "name VARCHAR(200) NOT NULL, disruption_type VARCHAR(64) NOT NULL, target_node_id VARCHAR(100) NOT NULL, "
        "duration_hours FLOAT NOT NULL, severity FLOAT NOT NULL, result_json TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()

    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    try:
        init_db()
        conn = sqlite3.connect(db_file)
        sim_cols = {row[1] for row in conn.execute("PRAGMA table_info(simulation_runs)").fetchall()}
        res_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(resilience_scenarios)").fetchall()
        }
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        conn.close()
        assert "snapshot_id" in sim_cols
        assert "snapshot_id" in res_cols
        assert "input_snapshots" in tables
    finally:
        os.environ.pop("VSMTOOL_DB_PATH", None)
