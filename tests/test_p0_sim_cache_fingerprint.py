"""P0-3 回归：DES 缓存复用必须按输入指纹校验，而不是"取最近一条"。

覆盖：
- 指纹对图谱/需求/工时/配置/产品/班次/日历覆盖均敏感，且对同一输入稳定；
- `compare-simulations` 仅在配置与图谱都未变化时命中缓存；
- 指纹缺失的历史记录（老库迁移后为 NULL）一律不复用；
- 老库（无 fingerprint 列）启动时自动补列。
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.db import get_session_factory, init_db
from backend.models import SimulationRun
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph
from backend.sim_cache import build_sim_fingerprint, find_reusable_run

CFG = {"sim_days": 5, "warmup_days": 1, "replications": 2, "base_seed": 42}


@pytest.fixture()
def client(tmp_path: Path):
    os.environ["VSMTOOL_DB_PATH"] = str(tmp_path / "test_p0_3.db")
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def _graph(ct: float = 60.0) -> dict:
    def proc(nid: str, label: str) -> dict:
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

    def inv(nid: str, label: str, qty: float) -> dict:
        return {
            "id": nid,
            "type": "inventory",
            "position": {"x": 0, "y": 0},
            "data": {"label": label, "productName": label, "quantity": qty, "delayTimeSec": 0},
        }

    def plain(nid: str, ntype: str, label: str) -> dict:
        return {"id": nid, "type": ntype, "position": {"x": 0, "y": 0}, "data": {"label": label}}

    def edge(eid: str, s: str, t: str) -> dict:
        return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": {"flowKind": "push"}}

    return {
        "nodes": [
            plain("s", "supplier", "供应商"),
            inv("i1", "原料仓", 0),
            proc("p1", "P1"),
            inv("i2", "在制品", 240),
            proc("p2", "P2"),
            plain("c", "customer", "客户"),
        ],
        "edges": [
            edge("e1", "s", "i1"),
            edge("e2", "i1", "p1"),
            edge("e3", "p1", "i2"),
            edge("e4", "i2", "p2"),
            edge("e5", "p2", "c"),
        ],
    }


def _base_kwargs(**over):
    kwargs = {
        "graph": VsmGraph.model_validate(_graph()),
        "customer_demand_per_day": 240.0,
        "available_time_sec_per_day": 28800.0,
        "config": SimulationConfigIn(sim_days=20, warmup_days=3, replications=5, base_seed=42),
        "products": [],
        "shift_calendars": {},
        "daily_working_sec_override": None,
    }
    kwargs.update(over)
    return kwargs


def test_fingerprint_is_stable_and_input_sensitive():
    fp = build_sim_fingerprint(**_base_kwargs())
    assert fp == build_sim_fingerprint(**_base_kwargs())  # 同一输入必须稳定

    assert build_sim_fingerprint(**_base_kwargs(config=SimulationConfigIn(sim_days=21, warmup_days=3))) != fp
    assert build_sim_fingerprint(**_base_kwargs(customer_demand_per_day=241.0)) != fp
    assert build_sim_fingerprint(**_base_kwargs(available_time_sec_per_day=27000.0)) != fp
    assert build_sim_fingerprint(**_base_kwargs(graph=VsmGraph.model_validate(_graph(ct=61.0)))) != fp
    assert build_sim_fingerprint(**_base_kwargs(daily_working_sec_override=25200.0)) != fp
    assert build_sim_fingerprint(**_base_kwargs(shift_calendars={"cal-1": 25200.0})) != fp
    products = [ProductOut(id="p1", project_id="pr", name="SKU-A", sku_code="A", daily_demand=240, mix_ratio=1.0)]
    assert build_sim_fingerprint(**_base_kwargs(products=products)) != fp


def test_compare_reuses_only_fingerprint_matched_runs(client: TestClient):
    proj = client.post("/api/projects/template/simvsm-example")
    assert proj.status_code == 201
    proj_id = proj.json()["id"]
    alt_ids = [a["id"] for a in proj.json()["alternatives"]]
    assert len(alt_ids) == 3

    def compare(cfg: dict, use_latest: bool = True):
        r = client.post(
            f"/api/projects/{proj_id}/compare-simulations",
            json={"use_latest_saved": use_latest, "config": cfg},
        )
        assert r.status_code == 200, r.text
        return {item["alternative_id"]: item for item in r.json()["items"]}

    # 第一轮：无缓存，全部实算
    first = compare(CFG, use_latest=False)
    assert all(not item["from_cache"] for item in first.values())

    # 第二轮：同配置 + 同图谱 → 全部命中缓存
    second = compare(CFG)
    assert all(item["from_cache"] for item in second.values())

    # 第三轮：仅改仿真配置 → 必须重算（旧实现会错误复用）
    third = compare({**CFG, "sim_days": 6})
    assert all(not item["from_cache"] for item in third.values())

    # 第四轮：改回原配置 → 命中第一轮结果
    fourth = compare(CFG)
    assert all(item["from_cache"] for item in fourth.values())

    # 第五轮：只改一个方案的图谱 → 仅该方案重算，其余仍命中缓存
    target = alt_ids[0]
    detail = client.get(f"/api/alternatives/{target}").json()
    graph = detail["graph"]
    edited = False
    for node in graph["nodes"]:
        data = node.get("data") or {}
        if "cycleTimeSec" in data:
            data["cycleTimeSec"] = float(data["cycleTimeSec"]) + 1.0
            edited = True
            break
    assert edited, "模板图谱中应至少存在一个带 cycleTimeSec 的工序节点"
    upd = client.put(f"/api/alternatives/{target}", json={"graph": graph})
    assert upd.status_code == 200, upd.text

    fifth = compare(CFG)
    assert fifth[target]["from_cache"] is False
    assert all(fifth[aid]["from_cache"] for aid in alt_ids[1:])


def test_legacy_run_without_fingerprint_is_not_reused(client: TestClient):
    proj = client.post("/api/projects/template/simvsm-example").json()
    proj_id = proj["id"]
    alt_id = proj["alternatives"][0]["id"]

    r = client.post(
        f"/api/projects/{proj_id}/compare-simulations",
        json={"use_latest_saved": False, "config": CFG},
    )
    assert r.status_code == 200, r.text
    baseline = {item["alternative_id"]: item["result"] for item in r.json()["items"]}[alt_id]

    # 伪造一条"更新但无指纹"的历史记录（模拟旧版本写入的数据），其产出被篡改为哨兵值
    tampered = dict(baseline)
    tampered["avg_daily_throughput"] = 12345.0
    with get_session_factory()() as db:
        db.add(
            SimulationRun(
                alternative_id=alt_id,
                status="completed",
                config_json=SimulationConfigIn().model_dump_json(),
                result_json=json.dumps(tampered, ensure_ascii=False),
                fingerprint=None,
            )
        )
        db.commit()

    r2 = client.post(
        f"/api/projects/{proj_id}/compare-simulations",
        json={"use_latest_saved": True, "config": CFG},
    )
    assert r2.status_code == 200, r2.text
    items = {item["alternative_id"]: item for item in r2.json()["items"]}
    # 旧实现会按 created_at desc 取到这条无指纹记录；新实现必须忽略它，仍命中本轮之前写入的带指纹缓存
    assert items[alt_id]["from_cache"] is True
    assert items[alt_id]["result"]["avg_daily_throughput"] != 12345.0
    assert items[alt_id]["result"]["avg_daily_throughput"] == baseline["avg_daily_throughput"]

    # 指纹查询本身也不会返回 NULL 记录
    with get_session_factory()() as db:
        assert find_reusable_run(db, alt_id, "no-such-fingerprint") is None


def test_legacy_database_gets_fingerprint_column(tmp_path: Path):
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_file)
    conn.execute(
        "CREATE TABLE simulation_runs (id VARCHAR(36) PRIMARY KEY, alternative_id VARCHAR(36) NOT NULL, "
        "status VARCHAR(32) NOT NULL, config_json TEXT NOT NULL, result_json TEXT NOT NULL, "
        "created_at DATETIME NOT NULL)"
    )
    conn.commit()
    conn.close()

    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    try:
        init_db()
        conn = sqlite3.connect(db_file)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(simulation_runs)").fetchall()}
        conn.close()
        assert "fingerprint" in cols
    finally:
        os.environ.pop("VSMTOOL_DB_PATH", None)
