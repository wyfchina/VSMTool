"""P1-2 回归：项目导出/导入完整性（v2 包）。

覆盖：
- 导出包 v2 附带仿真历史、韧性情景与现场证据（base64 内嵌），且不导出 fingerprint；
- 导入后三类数据数量与内容一致，证据文件可下载且字节一致；
- 导入的仿真记录 fingerprint 置空，不参与缓存复用；
- `include_evidence=false` 仅导出元数据，导入后不产生无法下载的悬空记录；
- v1 包仍可导入；非法 base64、超限内容被拒；导入包中的路径字段不会被用于落盘（无路径穿越）。
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app import create_app
from backend.config import get_evidence_root
from backend.db import get_session_factory
from backend.models import FieldEvidence, ResilienceScenario, SimulationRun

AVAIL = 28800.0
DEMAND = 400.0


@pytest.fixture()
def client(tmp_path: Path):
    os.environ["VSMTOOL_DB_PATH"] = str(tmp_path / "test_p1_2.db")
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
        json={"name": "P1-2 往返", "customer_demand_per_day": DEMAND, "available_time_sec_per_day": AVAIL},
    )
    assert proj.status_code == 201, proj.text
    proj_id = proj.json()["id"]
    alt = client.post(
        f"/api/projects/{proj_id}/alternatives",
        json={"name": "单线方案", "is_main": True, "graph": line_graph()},
    )
    assert alt.status_code == 201, alt.text
    return proj_id, alt.json()["id"]


def _add_evidence(alt_id: str, node_id: str = "p1", blob: bytes = b"\xff\xd8\xff\xe0fake-jpeg") -> str:
    ev_id = str(uuid.uuid4())
    root = get_evidence_root().resolve()
    relpath = f"{alt_id}/{ev_id}.jpg"
    target = (root / relpath).resolve()
    assert target.is_relative_to(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(blob)
    with get_session_factory()() as db:
        db.add(
            FieldEvidence(
                id=ev_id,
                alternative_id=alt_id,
                node_id=node_id,
                kind="photo",
                filename="现场照片.jpg",
                mime_type="image/jpeg",
                storage_relpath=relpath,
                size_bytes=len(blob),
                duration_sec=None,
                note="工位现场",
            )
        )
        db.commit()
    return ev_id


def _full_project(client: TestClient) -> tuple[str, str]:
    """建项目 + 跑一次仿真 + 建一个韧性情景 + 挂一条证据。"""
    proj_id, alt_id = _seed_project(client)

    sim = client.post(
        f"/api/alternatives/{alt_id}/simulate",
        json={
            "sim_days": 8.0,
            "warmup_days": 1.0,
            "replications": 1,
            "base_seed": 7,
            "ct_cv": 0.0,
            "enable_breakdowns": False,
            "enable_rework": False,
        },
    )
    assert sim.status_code == 201, sim.text

    res = client.post(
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
            "sim_days": 8.0,
            "warmup_days": 1.0,
            "replications": 1,
            "base_seed": 7,
            "ct_cv": 0.0,
            "enable_breakdowns": False,
            "enable_rework": False,
        },
    )
    assert res.status_code == 201, res.text

    _add_evidence(alt_id)
    return proj_id, alt_id


def _db_rows(model, alt_id: str) -> list:
    with get_session_factory()() as db:
        return db.scalars(select(model).where(model.alternative_id == alt_id)).all()


ALT_NAME = "单线方案"


def _bundle_alt(bundle: dict, name: str = ALT_NAME) -> dict:
    """导出包中按名称定位方案（新建项目时会自动带一个默认方案）。"""
    matches = [a for a in bundle["alternatives"] if a.get("name") == name]
    assert matches, f"导出包中找不到方案「{name}」"
    return matches[0]


def _imported_alt_id(project: dict, name: str = ALT_NAME) -> str:
    matches = [a for a in project["alternatives"] if a.get("name") == name]
    assert matches, f"导入项目中找不到方案「{name}」"
    return matches[0]["id"]


def test_export_v2_contains_history_and_evidence(client: TestClient):
    proj_id, alt_id = _full_project(client)

    r = client.get(f"/api/projects/{proj_id}/export")
    assert r.status_code == 200, r.text
    bundle = r.json()
    assert bundle["format"] == "vsmtool-project"
    # v3：在此基础上附带输入快照（见 tests/test_p1_snapshot_roundtrip.py）
    assert bundle["version"] == 3

    alt_item = _bundle_alt(bundle)
    assert len(alt_item["simulations"]) == 1
    assert "fingerprint" not in alt_item["simulations"][0]
    assert alt_item["simulations"][0]["result"]["avg_daily_throughput"] > 0

    assert len(alt_item["resilience_scenarios"]) == 1
    sc = alt_item["resilience_scenarios"][0]
    assert sc["disruption"]["disruption_type"] == "supplier_outage"
    assert sc["disruption"]["target_node_id"] == "supA"
    assert sc["result"]["resilience_score"] >= 0
    assert isinstance(sc["request"], dict)

    assert len(alt_item["evidence"]) == 1
    ev = alt_item["evidence"][0]
    assert ev["filename"] == "现场照片.jpg"
    assert ev["node_id"] == "p1"
    assert base64.b64decode(ev["content_base64"]) == b"\xff\xd8\xff\xe0fake-jpeg"
    assert ev["omitted"] is None


def test_roundtrip_restores_simulation_scenario_and_evidence(client: TestClient):
    proj_id, alt_id = _full_project(client)
    bundle = client.get(f"/api/projects/{proj_id}/export").json()

    imported = client.post("/api/projects/import", json=bundle)
    assert imported.status_code == 201, imported.text
    new_proj = imported.json()
    assert new_proj["id"] != proj_id
    new_alt_id = _imported_alt_id(new_proj)
    assert new_alt_id != alt_id

    # 仿真历史：数量一致、结果一致、fingerprint 置空（不参与缓存复用）
    src_runs = _db_rows(SimulationRun, alt_id)
    dst_runs = _db_rows(SimulationRun, new_alt_id)
    assert len(dst_runs) == len(src_runs) == 1
    assert dst_runs[0].fingerprint is None
    assert json.loads(dst_runs[0].result_json)["avg_daily_throughput"] == pytest.approx(
        json.loads(src_runs[0].result_json)["avg_daily_throughput"], abs=0.05
    )
    assert json.loads(dst_runs[0].config_json)["base_seed"] == 7

    # 韧性情景：扰动与结果一致，完整入参已保留
    dst_sc = _db_rows(ResilienceScenario, new_alt_id)
    assert len(dst_sc) == 1
    assert dst_sc[0].disruption_type == "supplier_outage"
    assert dst_sc[0].target_node_id == "supA"
    assert json.loads(dst_sc[0].request_json)["sim_days"] == pytest.approx(8.0)
    assert json.loads(dst_sc[0].result_json)["result"]["resilience_score"] == pytest.approx(
        json.loads(_db_rows(ResilienceScenario, alt_id)[0].result_json)["result"]["resilience_score"],
        abs=0.05,
    )

    # 现场证据：元数据一致、文件可下载且字节一致
    dst_ev = _db_rows(FieldEvidence, new_alt_id)
    assert len(dst_ev) == 1
    assert dst_ev[0].filename == "现场照片.jpg"
    assert dst_ev[0].node_id == "p1"
    assert dst_ev[0].note == "工位现场"
    listed = client.get(f"/api/alternatives/{new_alt_id}/evidence")
    assert listed.status_code == 200, listed.text
    ev_id = listed.json()[0]["id"]
    file_resp = client.get(f"/api/evidence/{ev_id}/file")
    assert file_resp.status_code == 200
    assert file_resp.content == b"\xff\xd8\xff\xe0fake-jpeg"


def test_export_without_evidence_content_imports_cleanly(client: TestClient):
    proj_id, alt_id = _full_project(client)
    bundle = client.get(f"/api/projects/{proj_id}/export", params={"include_evidence": "false"}).json()

    alt_item = _bundle_alt(bundle)
    assert alt_item["evidence"][0]["content_base64"] is None
    assert alt_item["evidence"][0]["omitted"] == "include_evidence=false"
    # 仿真与韧性情景仍完整导出
    assert len(alt_item["simulations"]) == 1
    assert len(alt_item["resilience_scenarios"]) == 1

    imported = client.post("/api/projects/import", json=bundle)
    assert imported.status_code == 201, imported.text
    new_alt_id = _imported_alt_id(imported.json())
    # 仅元数据的证据不还原，避免产生无法下载的悬空记录
    assert _db_rows(FieldEvidence, new_alt_id) == []
    assert len(_db_rows(SimulationRun, new_alt_id)) == 1
    assert len(_db_rows(ResilienceScenario, new_alt_id)) == 1


def test_v1_bundle_still_imports(client: TestClient):
    v1_bundle = {
        "format": "vsmtool-project",
        "version": 1,
        "project": {
            "name": "旧版项目",
            "description": "v1 包",
            "customer_demand_per_day": 300.0,
            "available_time_sec_per_day": AVAIL,
        },
        "products": [],
        "shift_calendars": [],
        "alternatives": [
            {
                "name": "旧方案",
                "description": "",
                "is_main": True,
                "sort_index": 0,
                "customer_demand_per_day": 300.0,
                "available_time_sec_per_day": AVAIL,
                "graph": line_graph(),
            }
        ],
    }
    r = client.post("/api/projects/import", json=v1_bundle)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["name"] == "旧版项目"
    assert len(body["alternatives"]) == 1
    new_alt_id = body["alternatives"][0]["id"]
    assert _db_rows(SimulationRun, new_alt_id) == []
    assert _db_rows(ResilienceScenario, new_alt_id) == []
    assert _db_rows(FieldEvidence, new_alt_id) == []


def _bundle_with_evidence(evidence_item: dict) -> dict:
    return {
        "format": "vsmtool-project",
        "version": 2,
        "project": {
            "name": "证据导入",
            "description": "",
            "customer_demand_per_day": DEMAND,
            "available_time_sec_per_day": AVAIL,
        },
        "products": [],
        "shift_calendars": [],
        "alternatives": [
            {
                "name": "方案",
                "description": "",
                "is_main": True,
                "sort_index": 0,
                "customer_demand_per_day": DEMAND,
                "available_time_sec_per_day": AVAIL,
                "graph": line_graph(),
                "evidence": [evidence_item],
            }
        ],
    }


def test_invalid_base64_is_rejected(client: TestClient):
    bundle = _bundle_with_evidence(
        {
            "node_id": "p1",
            "kind": "photo",
            "filename": "bad.jpg",
            "mime_type": "image/jpeg",
            "content_base64": "!!!not-base64!!!",
        }
    )
    r = client.post("/api/projects/import", json=bundle)
    assert r.status_code == 400, r.text
    assert "Base64" in r.json()["detail"]


def test_oversized_evidence_is_rejected(client: TestClient, monkeypatch):
    import backend.routes as routes_mod

    monkeypatch.setattr(routes_mod, "MAX_EVIDENCE_FILE_BYTES", 16)
    bundle = _bundle_with_evidence(
        {
            "node_id": "p1",
            "kind": "photo",
            "filename": "big.jpg",
            "mime_type": "image/jpeg",
            "content_base64": base64.b64encode(b"x" * 64).decode("ascii"),
        }
    )
    r = client.post("/api/projects/import", json=bundle)
    assert r.status_code == 400, r.text
    assert "上限" in r.json()["detail"]


def test_imported_paths_cannot_escape_evidence_root(client: TestClient, tmp_path: Path):
    bundle = _bundle_with_evidence(
        {
            "node_id": "p1",
            "kind": "photo",
            "filename": "../../evil.jpg",
            "mime_type": "image/jpeg",
            "storage_relpath": "../../evil.jpg",
            "content_base64": base64.b64encode(b"payload").decode("ascii"),
        }
    )
    r = client.post("/api/projects/import", json=bundle)
    assert r.status_code == 201, r.text
    new_alt_id = r.json()["alternatives"][0]["id"]

    root = get_evidence_root().resolve()
    rows = _db_rows(FieldEvidence, new_alt_id)
    assert len(rows) == 1
    stored = (root / rows[0].storage_relpath).resolve()
    assert stored.is_relative_to(root)
    assert stored.is_file()
    # 证据根目录之外没有落下任何文件
    escaped = (root.parent / "evil.jpg").resolve()
    assert not escaped.exists()
    assert not (tmp_path / "evil.jpg").exists()
