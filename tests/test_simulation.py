"""VSMTool Phase 2 离散事件仿真引擎与班次日历回归测试。"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph
from backend.seed import build_as_is_graph, build_to_be_graph
from backend.sim_engine import run_discrete_simulation


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_sim.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_simulation_determinism_and_five_state_sum():
    as_is = VsmGraph.model_validate(build_as_is_graph())
    cfg = SimulationConfigIn(sim_days=16.0, warmup_days=3.0, replications=3, base_seed=100)

    t0 = time.perf_counter()
    res1 = run_discrete_simulation(as_is, 400.0, 28800.0, cfg)
    elapsed = time.perf_counter() - t0
    res2 = run_discrete_simulation(as_is, 400.0, 28800.0, cfg)

    assert elapsed < 3.0
    assert res1.avg_daily_throughput == res2.avg_daily_throughput
    assert res1.avg_lead_time_days == res2.avg_lead_time_days
    assert res1.p95_lead_time_days == res2.p95_lead_time_days

    assert len(res1.process_metrics) == 4
    for pm in res1.process_metrics:
        total_pct = (
            pm.working_pct
            + pm.changeover_pct
            + pm.breakdown_pct
            + pm.blocked_pct
            + pm.starved_pct
        )
        assert 99.5 <= total_pct <= 100.5


def test_simulation_as_is_vs_to_be_physics():
    as_is = VsmGraph.model_validate(build_as_is_graph())
    to_be = VsmGraph.model_validate(build_to_be_graph())
    cfg = SimulationConfigIn(sim_days=24.0, warmup_days=4.0, replications=5, base_seed=42)

    r_as = run_discrete_simulation(as_is, 400.0, 28800.0, cfg)
    r_to = run_discrete_simulation(to_be, 400.0, 28800.0, cfg)

    # 现状图焊接为高负荷瓶颈（CT_eff ~81s > 72s 节拍），因此实际日产出受限且服务水平 < 100%
    assert r_as.sim_bottleneck_node_id == "proc-weld"
    assert r_as.sim_bottleneck_util_pct > 85.0
    assert r_as.avg_daily_throughput < 400.0

    # 未来图通过焊接优化与超市看板拉动，实际日产出、服务水平高于现状图，前置期与 WIP 显著下降
    assert r_to.avg_daily_throughput > r_as.avg_daily_throughput
    assert r_to.service_level_pct >= r_as.service_level_pct
    assert r_to.avg_lead_time_days < r_as.avg_lead_time_days * 0.55
    assert r_to.p95_lead_time_days < r_as.p95_lead_time_days * 0.65
    assert r_to.avg_wip_units < r_as.avg_wip_units * 0.55
    assert any(b.kanban_triggers > 0 for b in r_to.buffer_metrics if b.node_type == "supermarket")


def test_simulation_multiproduct_and_excludes_orphans():
    data = build_to_be_graph()
    data["nodes"].append(
        {
            "id": "proc-orphan",
            "type": "process",
            "position": {"x": 500, "y": 600},
            "data": {"label": "孤立工序", "cycleTimeSec": 40},
        }
    )
    graph = VsmGraph.model_validate(data)
    products = [
        ProductOut(id="p1", project_id="proj", name="A", sku_code="A1", daily_demand=240, mix_ratio=0.6),
        ProductOut(id="p2", project_id="proj", name="B", sku_code="B1", daily_demand=160, mix_ratio=0.4),
    ]
    cfg = SimulationConfigIn(sim_days=12.0, warmup_days=2.0, replications=2, base_seed=7)
    res = run_discrete_simulation(graph, 400.0, 28800.0, cfg, products=products)

    assert all(pm.node_id != "proc-orphan" for pm in res.process_metrics)
    # 多产品混线必然触发明显换型时间占比
    assert any(pm.changeover_pct > 1.0 for pm in res.process_metrics)


def test_phase2_simulation_and_calendar_api(client: TestClient):
    health = client.get("/api/health").json()
    assert int(health["phase"]) >= 2

    projects = client.get("/api/projects").json()
    proj = projects[0]
    assert len(proj["shift_calendars"]) == 3
    alt_as_is_id = proj["alternatives"][0]["id"]
    alt_to_be_id = proj["alternatives"][1]["id"]

    # 新增自定义班次日历
    cal_resp = client.post(
        f"/api/projects/{proj['id']}/shift-calendars",
        json={
            "name": "加班10小时单班",
            "workdays_per_week": 6,
            "shifts": [{"start_hour": 8.0, "end_hour": 18.0}],
        },
    )
    assert cal_resp.status_code == 201
    cal_id = cal_resp.json()["id"]
    assert cal_resp.json()["daily_working_sec"] == pytest.approx(36000.0)

    # 运行现状图与未来图仿真并持久化
    sim_as = client.post(
        f"/api/alternatives/{alt_as_is_id}/simulate",
        json={"sim_days": 20.0, "warmup_days": 3.0, "replications": 3, "base_seed": 42},
    )
    assert sim_as.status_code == 201
    run_id = sim_as.json()["id"]

    sim_to = client.post(
        f"/api/alternatives/{alt_to_be_id}/simulate",
        json={
            "sim_days": 20.0,
            "warmup_days": 3.0,
            "replications": 3,
            "base_seed": 42,
            "shift_calendar_id": cal_id,
        },
    )
    assert sim_to.status_code == 201
    assert sim_to.json()["result"]["daily_working_sec"] == pytest.approx(36000.0)

    # 查询历史仿真记录 & 删除
    hist = client.get(f"/api/alternatives/{alt_as_is_id}/simulations")
    assert hist.status_code == 200
    assert len(hist.json()) == 1
    assert hist.json()[0]["id"] == run_id

    assert client.delete(f"/api/simulations/{run_id}").status_code == 204
    assert client.delete(f"/api/shift-calendars/{cal_id}").status_code == 204
