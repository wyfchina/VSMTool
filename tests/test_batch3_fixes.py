"""第三批整改回归测试（#8, #18, #26, #27, #29, #30）。"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import backend.models as models_mod
from backend.app import create_app
from backend.db import Base, _ensure_schema_migrations, get_engine, get_session_factory
from backend.kpi_engine import calculate_vsm_kpis
from backend.models import InformationFlowModel, ShiftCalendar, SimulationRun
from backend.schemas import DisruptionSpec, ResilienceRequest, SimulationConfigIn, VsmGraph
from backend.sim_engine import run_discrete_simulation


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_batch3_fixes.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_overnight_shift_and_overlap_validation(client: TestClient):
    proj_id = client.get("/api/projects").json()[0]["id"]

    # #8 合法跨零点夜班：22:00 -> 06:00，休 30 分钟 = 7.5h = 27000s
    resp_ok = client.post(
        f"/api/projects/{proj_id}/shift-calendars",
        json={
            "name": "夜班 22-06",
            "workdays_per_week": 5,
            "active_days": [1, 2, 3, 4, 5],
            "shifts": [{"start_hour": 22.0, "end_hour": 6.0, "pause_minutes": 30.0}],
        },
    )
    assert resp_ok.status_code == 201
    cal_data = resp_ok.json()
    assert cal_data["daily_working_sec"] == pytest.approx(27000.0)

    # 早班 + 跨零点夜班无重叠（08-18 与 22-06）应成功
    resp_two = client.post(
        f"/api/projects/{proj_id}/shift-calendars",
        json={
            "name": "白+跨夜双班",
            "workdays_per_week": 5,
            "active_days": [1, 2, 3, 4, 5],
            "shifts": [
                {"start_hour": 8.0, "end_hour": 18.0, "pause_minutes": 60.0},
                {"start_hour": 22.0, "end_hour": 6.0, "pause_minutes": 30.0},
            ],
        },
    )
    assert resp_two.status_code == 201
    assert resp_two.json()["daily_working_sec"] == pytest.approx(9.0 * 3600 + 7.5 * 3600)

    # 开始等于结束 -> 400
    resp_eq = client.post(
        f"/api/projects/{proj_id}/shift-calendars",
        json={
            "name": "非法零时长",
            "shifts": [{"start_hour": 8.0, "end_hour": 8.0, "pause_minutes": 0.0}],
        },
    )
    assert resp_eq.status_code == 400

    # 普通时段重叠（08-17 与 16-24）-> 400
    resp_ov1 = client.post(
        f"/api/projects/{proj_id}/shift-calendars",
        json={
            "name": "重叠白晚班",
            "shifts": [
                {"start_hour": 8.0, "end_hour": 17.0, "pause_minutes": 0.0},
                {"start_hour": 16.0, "end_hour": 24.0, "pause_minutes": 0.0},
            ],
        },
    )
    assert resp_ov1.status_code == 400

    # 跨零点夜班与早班凌晨重叠（22-07 与 06-14）-> 400
    resp_ov2 = client.post(
        f"/api/projects/{proj_id}/shift-calendars",
        json={
            "name": "跨夜重叠",
            "shifts": [
                {"start_hour": 22.0, "end_hour": 7.0, "pause_minutes": 0.0},
                {"start_hour": 6.0, "end_hour": 14.0, "pause_minutes": 0.0},
            ],
        },
    )
    assert resp_ov2.status_code == 400

    # 休息时间 >= 班次总时长 -> 400
    resp_pause = client.post(
        f"/api/projects/{proj_id}/shift-calendars",
        json={
            "name": "休息超限",
            "shifts": [{"start_hour": 8.0, "end_hour": 10.0, "pause_minutes": 120.0}],
        },
    )
    assert resp_pause.status_code == 400


def test_async_simulation_progress_cancel_and_pruning(client: TestClient):
    proj = client.get("/api/projects").json()[0]
    alt_id = proj["alternatives"][0]["id"]

    # #18 异步仿真提交 (202) 与轮询直至 completed
    start_resp = client.post(
        f"/api/alternatives/{alt_id}/simulate/async",
        json={"sim_days": 8.0, "warmup_days": 1.0, "replications": 3, "base_seed": 10},
    )
    assert start_resp.status_code == 202
    job_id = start_resp.json()["job_id"]

    job = start_resp.json()
    deadline = time.monotonic() + 20.0
    while job["status"] in {"pending", "running"} and time.monotonic() < deadline:
        time.sleep(0.05)
        r = client.get(f"/api/simulations/jobs/{job_id}")
        assert r.status_code == 200
        job = r.json()

    assert job["status"] == "completed"
    assert job["progress_pct"] == 100.0
    assert job["completed_reps"] == 3
    assert job["run"] is not None
    assert job["run"]["result"]["avg_daily_throughput"] > 0

    # 异步取消测试：提交较大天数的 10 次复制并立即发出取消请求
    long_resp = client.post(
        f"/api/alternatives/{alt_id}/simulate/async",
        json={"sim_days": 30.0, "warmup_days": 3.0, "replications": 15, "base_seed": 99},
    )
    assert long_resp.status_code == 202
    long_job_id = long_resp.json()["job_id"]
    cancel_resp = client.post(f"/api/simulations/jobs/{long_job_id}/cancel")
    assert cancel_resp.status_code == 200

    # 等待该后台任务结束，确保线程在 fixture 卸载临时库前彻底退出
    c_job = cancel_resp.json()
    deadline = time.monotonic() + 20.0
    while c_job["status"] in {"pending", "running"} and time.monotonic() < deadline:
        time.sleep(0.05)
        c_job = client.get(f"/api/simulations/jobs/{long_job_id}").json()
    assert c_job["status"] in {"cancelled", "completed"}

    # 历史记录 20 条上限裁剪：再创建 21 次极快同步仿真，DB 中最终只保留 20 条
    for i in range(21):
        sr = client.post(
            f"/api/alternatives/{alt_id}/simulate",
            json={"sim_days": 3.0, "warmup_days": 0.5, "replications": 1, "base_seed": i + 1},
        )
        assert sr.status_code == 201

    with get_session_factory()() as db:
        cnt = db.scalar(
            select(func.count()).select_from(SimulationRun).where(SimulationRun.alternative_id == alt_id)
        )
        assert cnt == 20


def test_resilience_score_breakdown_and_readonly_gets(client: TestClient):
    # #26 确认未使用的 InformationFlow ORM 已移除，且轻量迁移函数可幂等执行
    assert not hasattr(models_mod, "InformationFlow")
    assert "information_flows" not in Base.metadata.tables
    _ensure_schema_migrations(get_engine())

    # 创建全新项目，检验 GET /vsm4 与 GET /projects 不写库
    created = client.post(
        "/api/projects",
        json={
            "name": "只读校验项目",
            "description": "",
            "customer_demand_per_day": 400.0,
            "available_time_sec_per_day": 28800.0,
        },
    ).json()
    new_proj_id = created["id"]
    new_alt_id = created["alternatives"][0]["id"]

    with get_session_factory()() as db:
        vsm4_before = db.scalar(
            select(func.count())
            .select_from(InformationFlowModel)
            .where(InformationFlowModel.alternative_id == new_alt_id)
        )
        cal_before = db.scalar(
            select(func.count())
            .select_from(ShiftCalendar)
            .where(ShiftCalendar.project_id == new_proj_id)
        )
        assert vsm4_before == 0
        assert cal_before >= 1

    # 调用 GET 接口不应触发任何写库
    assert client.get(f"/api/alternatives/{new_alt_id}/vsm4").status_code == 200
    assert client.get("/api/projects").status_code == 200
    assert client.get(f"/api/projects/{new_proj_id}").status_code == 200
    assert client.get(f"/api/projects/{new_proj_id}/shift-calendars").status_code == 200

    with get_session_factory()() as db:
        vsm4_after = db.scalar(
            select(func.count())
            .select_from(InformationFlowModel)
            .where(InformationFlowModel.alternative_id == new_alt_id)
        )
        assert vsm4_after == 0

    # #27 韧性评分分解验证（使用示例项目现状图）
    seed_proj = next(p for p in client.get("/api/projects").json() if p["id"] != new_proj_id)
    seed_alt_id = seed_proj["alternatives"][0]["id"]
    res_resp = client.post(
        f"/api/alternatives/{seed_alt_id}/resilience",
        json=ResilienceRequest(
            name="评分透明测试",
            disruption=DisruptionSpec(
                disruption_type="supplier_outage",
                start_day=4.0,
                duration_days=3.0,
                severity=1.0,
            ),
            sim_days=14.0,
            warmup_days=2.0,
            replications=2,
            base_seed=42,
        ).model_dump(),
    )
    assert res_resp.status_code == 201
    res_data = res_resp.json()["result"]
    bd = res_data["score_breakdown"]
    assert len(bd) == 3
    assert sum(item["weight_pct"] for item in bd) == pytest.approx(100.0)
    assert sum(item["weighted_score"] for item in bd) == pytest.approx(res_data["resilience_score"], abs=0.25)
    assert res_data["total_lost_units"] >= 0.0


def test_health_version_and_static_des_steady_consistency(client: TestClient):
    # #30 健康检查同时保留 phase="3" 并给出 version="0.3.0"
    health = client.get("/api/health").json()
    assert health["phase"] == "3"
    assert health["version"] == "0.3.0"

    # #29 静态理论产能与无波动稳态 DES 瓶颈日产出一致性测试（偏差 <= 8%）
    demand = 400.0
    avail_sec = 28800.0
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {
                    "id": "sup",
                    "type": "supplier",
                    "position": {"x": 0, "y": 0},
                    "data": {"label": "原料商", "deliveryFrequencyDays": 1, "batchSize": 1000, "reliabilityPct": 100},
                },
                {
                    "id": "i0",
                    "type": "inventory",
                    "position": {"x": 120, "y": 0},
                    "data": {"label": "原料库", "quantity": 2000},
                },
                {
                    "id": "p1",
                    "type": "process",
                    "position": {"x": 240, "y": 0},
                    "data": {
                        "label": "前加工",
                        "cycleTimeSec": 45,
                        "changeoverTimeSec": 0,
                        "batchSize": 500,
                        "machines": 1,
                        "operators": 1,
                        "uptimePct": 100,
                        "yieldPct": 100,
                    },
                },
                {
                    "id": "i1",
                    "type": "inventory",
                    "position": {"x": 360, "y": 0},
                    "data": {"label": "中间库", "quantity": 400},
                },
                {
                    "id": "p2",
                    "type": "process",
                    "position": {"x": 480, "y": 0},
                    "data": {
                        "label": "瓶颈装配",
                        "cycleTimeSec": 60,
                        "changeoverTimeSec": 0,
                        "batchSize": 500,
                        "machines": 1,
                        "operators": 1,
                        "uptimePct": 100,
                        "yieldPct": 100,
                    },
                },
                {
                    "id": "i2",
                    "type": "inventory",
                    "position": {"x": 600, "y": 0},
                    "data": {"label": "成品库", "quantity": 400},
                },
                {
                    "id": "cust",
                    "type": "customer",
                    "position": {"x": 720, "y": 0},
                    "data": {"label": "客户", "dailyDemand": demand},
                },
            ],
            "edges": [
                {"id": "e1", "source": "sup", "target": "i0", "data": {"flowKind": "transport", "transitDays": 0.5}},
                {"id": "e2", "source": "i0", "target": "p1", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "p1", "target": "i1", "data": {"flowKind": "push"}},
                {"id": "e4", "source": "i1", "target": "p2", "data": {"flowKind": "push"}},
                {"id": "e5", "source": "p2", "target": "i2", "data": {"flowKind": "push"}},
                {"id": "e6", "source": "i2", "target": "cust", "data": {"flowKind": "transport", "transitDays": 0.0}},
            ],
        }
    )

    static_res = calculate_vsm_kpis(g, demand, avail_sec)
    assert static_res.bottleneck_node_id == "p2"
    # P2 CT=60s，8h=28800s，设备理论总产能 = 480 件/天；主指标按当前需求结构封顶于需求
    assert static_res.capacity_basis == "demand_constrained"
    assert static_res.theoretical_daily_capacity == pytest.approx(demand, rel=1e-3)
    assert static_res.unconstrained_daily_capacity == pytest.approx(480.0, rel=1e-3)

    des_res = run_discrete_simulation(
        graph=g,
        customer_demand_per_day=demand,
        available_time_sec_per_day=avail_sec,
        config=SimulationConfigIn(
            sim_days=14.0,
            warmup_days=4.0,
            replications=1,
            base_seed=42,
            ct_cv=0.0,
            enable_breakdowns=False,
            enable_rework=False,
        ),
    )
    # 推式稳态下瓶颈实际日产出与设备理论总产能一致（<= 5%），且客户日发货贴合客户日需求（<= 5%）
    assert abs(des_res.bottleneck_daily_output - static_res.unconstrained_daily_capacity) / static_res.unconstrained_daily_capacity <= 0.05
    assert abs(des_res.avg_daily_throughput - static_res.unconstrained_daily_capacity) / static_res.unconstrained_daily_capacity <= 0.05
    assert abs(des_res.customer_daily_shipments - demand) / demand <= 0.05
