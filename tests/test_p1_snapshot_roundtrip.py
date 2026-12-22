"""B-2 回归：导出/导入必须携带输入快照，历史结果迁移后仍可查看当时图谱与按当时输入重跑。

覆盖：
- v3 导出包附带被历史结果引用的输入快照（含可复算输入），历史记录以 input_hash 引用快照；
- 导入后快照按方案去重还原，历史记录仍绑定快照，改图后的旧结果仍被标记为"基于旧输入"；
- 导入后的历史记录可以按快照重跑，并复现原结果；
- 快照内容被改动（哈希与内容不一致）时导入被拒且不落库；
- v2 包（无快照字段）仍可导入，历史记录仅作展示、不可重跑；快照条数超限被拒。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app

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
    os.environ["VSMTOOL_DB_PATH"] = str(tmp_path / "test_b2.db")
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


def _bump_cycle_time(client: TestClient, alt_id: str, delta: float) -> None:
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


def _alt_item_with_history(bundle: dict) -> dict:
    for item in bundle["alternatives"]:
        if item.get("simulations") or item.get("resilience_scenarios"):
            return item
    raise AssertionError("导出包中没有带历史记录的方案")


def _imported_alt_with_runs(client: TestClient, project: dict) -> tuple[str, dict]:
    for alt in project["alternatives"]:
        runs = client.get(f"/api/alternatives/{alt['id']}/simulations").json()
        if runs:
            return alt["id"], runs[0]
    raise AssertionError("导入项目中没有仿真历史")


def test_export_bundle_carries_input_snapshots(client: TestClient):
    proj_id, alt_id = _project(client)
    run = _simulate(client, alt_id)

    bundle = client.get(f"/api/projects/{proj_id}/export").json()
    assert bundle["version"] == 3

    alt_item = _alt_item_with_history(bundle)
    assert len(alt_item["input_snapshots"]) == 1
    snap = alt_item["input_snapshots"][0]
    assert snap["input_hash"] == run["snapshot"]["input_hash"]
    assert snap["config_kind"] == "simulation"
    assert len(snap["graph"]["nodes"]) == run["snapshot"]["node_count"]
    assert len(snap["graph"]["edges"]) == run["snapshot"]["edge_count"]
    assert snap["config"]["sim_days"] == CFG["sim_days"]
    assert alt_item["simulations"][0]["snapshot_input_hash"] == snap["input_hash"]
    # 指纹仍不导出，避免跨库误复用
    assert "fingerprint" not in alt_item["simulations"][0]


def test_import_keeps_snapshot_and_rerun_matches_original(client: TestClient):
    proj_id, alt_id = _project(client)
    original = _simulate(client, alt_id)
    original_nodes = [
        n["id"] for n in client.get(f"/api/alternatives/{alt_id}").json()["graph"]["nodes"]
    ]
    # 改图后导出：包内方案图谱是"当前画布"，快照是"当时输入"
    _bump_cycle_time(client, alt_id, delta=600.0)
    bundle = client.get(f"/api/projects/{proj_id}/export").json()

    imported = client.post("/api/projects/import", json=bundle)
    assert imported.status_code == 201, imported.text
    new_alt_id, new_run = _imported_alt_with_runs(client, imported.json())

    assert new_run["snapshot"] is not None
    assert new_run["snapshot"]["input_hash"] == original["snapshot"]["input_hash"]
    assert new_run["snapshot"]["graph_changed"] is True

    detail = client.get(f"/api/input-snapshots/{new_run['snapshot']['id']}").json()
    assert [n["id"] for n in detail["graph"]["nodes"]] == original_nodes
    assert detail["config"]["sim_days"] == CFG["sim_days"]

    rerun = client.post(f"/api/simulations/{new_run['id']}/rerun")
    assert rerun.status_code == 201, rerun.text
    body = rerun.json()
    assert body["snapshot"]["id"] == new_run["snapshot"]["id"]
    assert body["result"] == original["result"]

    # 重跑结果仍归属导入后的方案
    listed = client.get(f"/api/alternatives/{new_alt_id}/simulations").json()
    assert any(r["id"] == body["id"] for r in listed)


def test_resilience_snapshot_survives_roundtrip(client: TestClient):
    proj_id, alt_id = _project(client)
    r = client.post(f"/api/alternatives/{alt_id}/resilience", json=RESILIENCE)
    assert r.status_code == 201, r.text
    sc = r.json()

    bundle = client.get(f"/api/projects/{proj_id}/export").json()
    alt_item = _alt_item_with_history(bundle)
    kinds = {snap["config_kind"] for snap in alt_item["input_snapshots"]}
    assert "resilience" in kinds
    assert alt_item["resilience_scenarios"][0]["snapshot_input_hash"] == sc["snapshot"][
        "input_hash"
    ]

    imported = client.post("/api/projects/import", json=bundle)
    assert imported.status_code == 201, imported.text
    new_sc = None
    for alt in imported.json()["alternatives"]:
        scenarios = client.get(f"/api/alternatives/{alt['id']}/resilience").json()
        if scenarios:
            new_sc = scenarios[0]
            break
    assert new_sc is not None
    assert new_sc["snapshot"]["input_hash"] == sc["snapshot"]["input_hash"]

    rerun = client.post(f"/api/resilience/{new_sc['id']}/rerun")
    assert rerun.status_code == 201, rerun.text
    assert rerun.json()["result"] == sc["result"]


def test_tampered_snapshot_is_rejected(client: TestClient):
    proj_id, alt_id = _project(client)
    _simulate(client, alt_id)
    bundle = client.get(f"/api/projects/{proj_id}/export").json()

    alt_item = _alt_item_with_history(bundle)
    snap = alt_item["input_snapshots"][0]
    node = next(
        n for n in snap["graph"]["nodes"] if "cycleTimeSec" in (n.get("data") or {})
    )
    node["data"]["cycleTimeSec"] = float(node["data"]["cycleTimeSec"]) + 5.0

    before = len(client.get("/api/projects").json())
    r = client.post("/api/projects/import", json=bundle)
    assert r.status_code == 400, r.text
    assert "哈希不一致" in r.json()["detail"]
    # 导入失败必须整体回滚，不留下半成品项目
    assert len(client.get("/api/projects").json()) == before


def test_v2_bundle_without_snapshots_still_imports(client: TestClient):
    proj_id, alt_id = _project(client)
    _simulate(client, alt_id)
    bundle = client.get(f"/api/projects/{proj_id}/export").json()
    bundle["version"] = 2
    for alt_item in bundle["alternatives"]:
        alt_item.pop("input_snapshots", None)
        for sim in alt_item.get("simulations", []):
            sim.pop("snapshot_input_hash", None)

    imported = client.post("/api/projects/import", json=bundle)
    assert imported.status_code == 201, imported.text
    _new_alt_id, new_run = _imported_alt_with_runs(client, imported.json())
    assert new_run["snapshot"] is None

    rerun = client.post(f"/api/simulations/{new_run['id']}/rerun")
    assert rerun.status_code == 400
    assert "快照" in rerun.json()["detail"]


def test_snapshot_count_limit_is_enforced(client: TestClient, monkeypatch):
    import backend.routes as routes_mod

    proj_id, alt_id = _project(client)
    _simulate(client, alt_id)
    bundle = client.get(f"/api/projects/{proj_id}/export").json()

    monkeypatch.setattr(routes_mod, "MAX_IMPORT_SNAPSHOTS", 0)
    r = client.post("/api/projects/import", json=bundle)
    assert r.status_code == 400, r.text
    assert "上限" in r.json()["detail"]
