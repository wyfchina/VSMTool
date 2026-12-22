"""SimVSM 对标第二批高优先补强（4类精益新节点、多产品明细与加权CT、PPS排程间隔、交付准交率、DES多方案对比）回归测试。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph
from backend.sim_engine import run_discrete_simulation


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_batch2.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_batch2_specialized_nodes_and_weighted_product_entries():
    prods = [
        ProductOut(id="p1", project_id="pr", name="SKU-A", sku_code="A", daily_demand=300, mix_ratio=0.75),
        ProductOut(id="p2", project_id="pr", name="SKU-B", sku_code="B", daily_demand=100, mix_ratio=0.25),
    ]
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {
                    "id": "sup1",
                    "type": "supplier",
                    "position": {"x": 0, "y": 100},
                    "data": {"label": "供应商", "deliveryFrequencyDays": 2, "batchSize": 800},
                },
                {
                    "id": "itr1",
                    "type": "internal_transport",
                    "position": {"x": 150, "y": 200},
                    "data": {"label": "厂内AGV", "transportationTimeMin": 15},
                },
                {
                    "id": "lp1",
                    "type": "lead_process",
                    "position": {"x": 320, "y": 200},
                    "data": {"label": "固化烤炉", "leadTimeMin": 30, "maxConcurrency": 20, "isValueAdding": True},
                },
                {
                    "id": "fifo1",
                    "type": "fifo_lane",
                    "position": {"x": 500, "y": 200},
                    "data": {"label": "固化后FIFO", "quantity": 0, "maxCapacity": 40},
                },
                {
                    "id": "asm1",
                    "type": "assembly_process",
                    "position": {"x": 680, "y": 200},
                    "data": {
                        "label": "总装工位",
                        "cycleTimeSec": 40,
                        "bomMultiplier": 2,
                        "productEntries": [
                            {"productName": "SKU-A", "cycleTimeSec": 40, "yieldPct": 100},
                            {"productName": "SKU-B", "cycleTimeSec": 80, "yieldPct": 100},
                        ],
                    },
                },
                {
                    "id": "cust1",
                    "type": "customer",
                    "position": {"x": 900, "y": 100},
                    "data": {"label": "整车厂", "leadTimeThresholdHours": 2.0},
                },
                {
                    "id": "ctrl1",
                    "type": "control",
                    "position": {"x": 450, "y": 30},
                    "data": {"label": "PPS", "dispositionIntervalHours": 12.0, "extraLotSize": 10},
                },
            ],
            "edges": [
                {"id": "e1", "source": "sup1", "target": "itr1", "data": {"flowKind": "transport"}},
                {"id": "e2", "source": "itr1", "target": "lp1", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "lp1", "target": "fifo1", "data": {"flowKind": "fifo"}},
                {"id": "e4", "source": "fifo1", "target": "asm1", "data": {"flowKind": "push"}},
                {"id": "e5", "source": "asm1", "target": "cust1", "data": {"flowKind": "push"}},
            ],
        }
    )

    kpi = calculate_vsm_kpis(g, 400.0, 28800.0, products=prods)
    # 厂内AGV 15分钟 = 900s (NVA); 固化烤炉 30分钟 = 1800s (VA); 总装加权CT = 0.75*40 + 0.25*80 = 50s
    assert kpi.total_nva_sec >= 900.0
    assert kpi.total_va_sec == pytest.approx(1800.0 + 50.0, rel=1e-3)
    asm_pm = next(m for m in kpi.process_metrics if m.node_id == "asm1")
    assert asm_pm.process_kind == "assembly_process"
    assert asm_pm.cycle_time_sec == pytest.approx(50.0)
    assert asm_pm.product_ct_breakdown == {"SKU-A": 40.0, "SKU-B": 80.0}
    # lead_process 不应触发单件超节拍告警
    assert not any(w.node_id == "lp1" and w.code == "exceeds_takt" for w in kpi.warnings)

    sim = run_discrete_simulation(
        graph=g,
        customer_demand_per_day=400.0,
        available_time_sec_per_day=28800.0,
        config=SimulationConfigIn(sim_days=6, warmup_days=1, replications=2, base_seed=42),
        products=prods,
    )
    assert sim.pps_disposition_hours == pytest.approx(12.0)
    assert 0.0 <= sim.on_time_delivery_pct <= 100.0


def test_api_compare_simulations(client: TestClient):
    tpl = client.post("/api/projects/template/simvsm-example")
    assert tpl.status_code == 201
    proj = tpl.json()
    proj_id = proj["id"]

    # 第一轮：同配置实时计算并持久化
    r1 = client.post(
        f"/api/projects/{proj_id}/compare-simulations",
        json={
            "use_latest_saved": False,
            "config": {"sim_days": 5, "warmup_days": 1, "replications": 2, "base_seed": 42},
        },
    )
    assert r1.status_code == 200, r1.text
    cmp1 = r1.json()
    assert len(cmp1["items"]) == 3
    assert all(not item["from_cache"] for item in cmp1["items"])
    # 方案一（缩短铣削周期）比现状基线具有更高日产出或更优服务水平
    base_item = cmp1["items"][0]
    alt1_item = cmp1["items"][1]
    assert alt1_item["result"]["avg_daily_throughput"] >= base_item["result"]["avg_daily_throughput"]

    # 第二轮：开启 use_latest_saved 且配置与图谱均未变化 → 应命中缓存
    r2 = client.post(
        f"/api/projects/{proj_id}/compare-simulations",
        json={
            "use_latest_saved": True,
            "config": {"sim_days": 5, "warmup_days": 1, "replications": 2, "base_seed": 42},
        },
    )
    assert r2.status_code == 200
    cmp2 = r2.json()
    assert all(item["from_cache"] for item in cmp2["items"])

    # 第三轮：仅改仿真配置 → 不得复用旧结果（缓存按输入指纹校验）
    r3 = client.post(
        f"/api/projects/{proj_id}/compare-simulations",
        json={
            "use_latest_saved": True,
            "config": {"sim_days": 6, "warmup_days": 1, "replications": 2, "base_seed": 42},
        },
    )
    assert r3.status_code == 200
    cmp3 = r3.json()
    assert all(not item["from_cache"] for item in cmp3["items"])
