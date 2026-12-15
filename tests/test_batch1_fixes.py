"""第一批高优先级整改回归测试（#1, #2, #4, #5, #11, #16）。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import FRONTEND_DIST_DIR
from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import SimulationConfigIn, VsmGraph
from backend.sim_engine import run_discrete_simulation


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_fixes.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_spa_path_traversal_blocked_and_no_open_cors(client: TestClient):
    if FRONTEND_DIST_DIR.exists():
        for path in [
            "/..%2f..%2fpyproject.toml",
            "/%2e%2e/%2e%2e/pyproject.toml",
            "/..%5c..%5cpyproject.toml",
        ]:
            resp = client.get(path)
            assert resp.status_code == 404
            assert "fastapi" not in resp.text

    cors_resp = client.get("/api/projects", headers={"Origin": "http://evil.example"})
    assert cors_resp.status_code == 200
    assert "access-control-allow-origin" not in cors_resp.headers


def test_import_validation_rollback_and_unique_main(client: TestClient):
    base = {
        "format": "vsmtool-project",
        "version": 1,
        "project": {"name": "Test"},
        "alternatives": [{"name": "A", "graph": {"nodes": [], "edges": []}}],
    }

    r_bad_shift = client.post(
        "/api/projects/import",
        json={**base, "shift_calendars": [{"id": "c1", "name": "bad", "shifts_json": "not-json"}]},
    )
    assert r_bad_shift.status_code == 400
    assert client.get("/api/projects").status_code == 200

    r_neg_dem = client.post(
        "/api/projects/import",
        json={**base, "project": {"name": "Test", "customer_demand_per_day": -50}},
    )
    assert r_neg_dem.status_code == 400

    r_bad_dem = client.post(
        "/api/projects/import",
        json={**base, "project": {"name": "Test", "customer_demand_per_day": "abc"}},
    )
    assert r_bad_dem.status_code == 400

    r_bad_node = client.post(
        "/api/projects/import",
        json={
            **base,
            "alternatives": [{"name": "A", "graph": {"nodes": [{"id": "x", "type": "bogus"}], "edges": []}}],
        },
    )
    assert r_bad_node.status_code == 400

    r_two_main = client.post(
        "/api/projects/import",
        json={
            **base,
            "alternatives": [
                {"name": "A", "is_main": True, "graph": {"nodes": [], "edges": []}},
                {"name": "B", "is_main": True, "graph": {"nodes": [], "edges": []}},
            ],
        },
    )
    assert r_two_main.status_code == 201
    mains = [a["is_main"] for a in r_two_main.json()["alternatives"]]
    assert mains == [True, False]


def test_parallel_machines_va_and_downstream_yield_propagation():
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "s", "type": "supplier", "position": {"x": 0, "y": 0}, "data": {"label": "S"}},
                {
                    "id": "p1",
                    "type": "process",
                    "position": {"x": 120, "y": 0},
                    "data": {"label": "P1", "cycleTimeSec": 60, "machines": 2, "yieldPct": 100},
                },
                {
                    "id": "p2",
                    "type": "process",
                    "position": {"x": 240, "y": 0},
                    "data": {"label": "P2", "cycleTimeSec": 60, "machines": 1, "yieldPct": 50},
                },
                {"id": "c", "type": "customer", "position": {"x": 360, "y": 0}, "data": {"label": "C"}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "p1", "data": {"flowKind": "push"}},
                {"id": "e2", "source": "p1", "target": "p2", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "p2", "target": "c", "data": {"flowKind": "push"}},
            ],
        }
    )

    k = calculate_vsm_kpis(g, customer_demand_per_day=400.0, available_time_sec_per_day=28800.0)
    # P1(CT=60s, 2台并行) + P2(CT=60s) -> 单件增值时间为 120s，不因并行设备而减半
    assert k.total_va_sec == pytest.approx(120.0)

    pm = {m.node_id: m for m in k.process_metrics}
    assert pm["p1"].va_time_sec == pytest.approx(60.0)
    assert pm["p1"].net_process_sec == pytest.approx(30.0)
    # P2 良率 50% 传导至 P1，使 P1 需要供给 800 件/天 -> bom_multiplier=2.0，负荷约为 83.33%
    assert pm["p1"].bom_multiplier == pytest.approx(2.0)
    assert pm["p1"].load_ratio_pct == pytest.approx(83.33, abs=0.1)
    assert pm["p2"].bom_multiplier == pytest.approx(1.0)


def test_foreign_order_time_share_does_not_trigger_per_unit_changeover():
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "s", "type": "supplier", "position": {"x": 0, "y": 0}, "data": {"label": "S"}},
                {"id": "i0", "type": "inventory", "position": {"x": 100, "y": 0}, "data": {"label": "I0", "quantity": 500}},
                {
                    "id": "p1",
                    "type": "process",
                    "position": {"x": 220, "y": 0},
                    "data": {
                        "label": "P1",
                        "cycleTimeSec": 60,
                        "changeoverTimeSec": 1200,
                        "batchSize": 250,
                        "machines": 1,
                        "uptimePct": 100,
                        "yieldPct": 100,
                        "foreignOrders": [{"name": "外单", "mode": "time_share", "occupiedPct": 10}],
                    },
                },
                {"id": "i1", "type": "inventory", "position": {"x": 340, "y": 0}, "data": {"label": "I1", "quantity": 500}},
                {"id": "c", "type": "customer", "position": {"x": 460, "y": 0}, "data": {"label": "C"}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "i0", "data": {"flowKind": "transport", "transitDays": 1.0}},
                {"id": "e2", "source": "i0", "target": "p1", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "p1", "target": "i1", "data": {"flowKind": "push"}},
                {"id": "e4", "source": "i1", "target": "c", "data": {"flowKind": "transport", "transitDays": 0.0}},
            ],
        }
    )

    k = calculate_vsm_kpis(g, customer_demand_per_day=450.0, available_time_sec_per_day=28800.0)
    static_cap = k.process_metrics[0].daily_capacity

    sim = run_discrete_simulation(
        graph=g,
        customer_demand_per_day=450.0,
        available_time_sec_per_day=28800.0,
        config=SimulationConfigIn(
            sim_days=14.0,
            warmup_days=2.0,
            replications=2,
            ct_cv=0.0,
            enable_breakdowns=False,
        ),
    )
    p1_sim = sim.process_metrics[0]
    sim_daily_proc = p1_sim.completed_units / 12.0
    # 恢复正常产能（静态约 400 件/天，误差不超过 10%，且外单占约 10%）
    assert abs(sim_daily_proc - static_cap) / static_cap <= 0.10
    assert 7.0 <= p1_sim.foreign_working_pct <= 13.0
    assert p1_sim.changeover_pct < 15.0
