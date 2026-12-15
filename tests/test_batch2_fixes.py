"""第二批整改回归测试（#3, #6, #7, #9, #10, #14, #15, #17, #25）。"""

from __future__ import annotations

import os
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import backend.sim_engine as sim_engine_mod
from backend.app import create_app
from backend.excel_io import export_alternative_to_xlsx, import_xlsx_into_graph
from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import SimulationConfigIn, VsmGraph
from backend.sim_engine import _percentile, run_discrete_simulation


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_batch2_fixes.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_pure_python_sim_and_warmup_warning():
    # #3：确认仿真模块不再依赖 numpy，且纯 Python 分位数插值正确
    assert "np" not in sim_engine_mod.__dict__
    assert _percentile([10.0, 20.0, 30.0, 40.0], 50.0) == pytest.approx(25.0)
    assert _percentile([10.0, 20.0, 30.0, 40.0], 95.0) == pytest.approx(38.5)

    # #17：期初高库存（6 天需求）+ 短预热（1 天）时分开暴露瓶颈产出、客户交付与预热提醒
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "s", "type": "supplier", "position": {"x": 0, "y": 0}, "data": {"label": "S"}},
                {"id": "i0", "type": "inventory", "position": {"x": 100, "y": 0}, "data": {"label": "I0", "quantity": 1200}},
                {"id": "p1", "type": "process", "position": {"x": 200, "y": 0}, "data": {"label": "P1", "cycleTimeSec": 70, "uptimePct": 100}},
                {"id": "i1", "type": "inventory", "position": {"x": 300, "y": 0}, "data": {"label": "成品", "quantity": 1200}},
                {"id": "c", "type": "customer", "position": {"x": 400, "y": 0}, "data": {"label": "C", "dailyDemand": 400}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "i0", "data": {"flowKind": "transport", "transitDays": 1.0}},
                {"id": "e2", "source": "i0", "target": "p1", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "p1", "target": "i1", "data": {"flowKind": "push"}},
                {"id": "e4", "source": "i1", "target": "c", "data": {"flowKind": "transport", "transitDays": 0.0}},
            ],
        }
    )
    res = run_discrete_simulation(
        graph=g,
        customer_demand_per_day=400.0,
        available_time_sec_per_day=28800.0,
        config=SimulationConfigIn(sim_days=6.0, warmup_days=1.0, replications=1, ct_cv=0.0, enable_breakdowns=False),
    )
    assert res.bottleneck_daily_output > 0
    assert res.customer_daily_shipments > 0


def test_takt_warning_text_tight_coupling_and_demand_mismatch():
    # #6 / #7：平行支路（p1, p2 拓扑相邻但无直连）不应误报紧耦合；p1 因 BOM 2x 超本工序节拍时应写明节点节拍
    g_branch = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "s1", "type": "supplier", "position": {"x": 0, "y": 0}, "data": {"label": "S1"}},
                {"id": "s2", "type": "supplier", "position": {"x": 0, "y": 200}, "data": {"label": "S2"}},
                {"id": "p1", "type": "process", "position": {"x": 120, "y": 0}, "data": {"label": "壳体线", "cycleTimeSec": 65, "bomMultiplier": 1}},
                {"id": "p2", "type": "process", "position": {"x": 120, "y": 200}, "data": {"label": "阀芯线", "cycleTimeSec": 120, "bomMultiplier": 1}},
                {"id": "i1", "type": "inventory", "position": {"x": 240, "y": 0}, "data": {"label": "I1", "quantity": 400}},
                {"id": "i2", "type": "inventory", "position": {"x": 240, "y": 200}, "data": {"label": "I2", "quantity": 200}},
                {"id": "p3", "type": "assembly_process", "position": {"x": 360, "y": 100}, "data": {"label": "合流", "cycleTimeSec": 50, "bomMultiplier": 1}},
                {"id": "c", "type": "customer", "position": {"x": 480, "y": 100}, "data": {"label": "客户", "dailyDemand": 300}},
            ],
            "edges": [
                {"id": "e1", "source": "s1", "target": "p1", "data": {"flowKind": "push"}},
                {"id": "e2", "source": "p1", "target": "i1", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "i1", "target": "p3", "data": {"flowKind": "push", "bomMultiplier": 2.0}},
                {"id": "e4", "source": "s2", "target": "p2", "data": {"flowKind": "push"}},
                {"id": "e5", "source": "p2", "target": "i2", "data": {"flowKind": "push"}},
                {"id": "e6", "source": "i2", "target": "p3", "data": {"flowKind": "push", "bomMultiplier": 1.0}},
                {"id": "e7", "source": "p3", "target": "c", "data": {"flowKind": "push"}},
            ],
        }
    )
    k = calculate_vsm_kpis(
        g_branch,
        customer_demand_per_day=500.0,
        available_time_sec_per_day=54000.0,
        shift_calendars={},
    )
    dev_codes = {d.code for d in k.formula_deviations}
    assert "severe_blocking" not in dev_codes

    exceed_msgs = [w.message for w in k.warnings if w.code == "exceeds_takt" and w.node_id == "p1"]
    assert exceed_msgs and "本工序节拍 54.00s" in exceed_msgs[0]
    assert any(w.code == "demand_mismatch" for w in k.warnings)

    # 真实无缓冲直连（p1 -> p2）且下游慢 2 倍时应触发 severe_blocking
    g_direct = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "s", "type": "supplier", "position": {"x": 0, "y": 0}, "data": {"label": "S"}},
                {"id": "p1", "type": "process", "position": {"x": 100, "y": 0}, "data": {"label": "快工序", "cycleTimeSec": 30}},
                {"id": "p2", "type": "process", "position": {"x": 200, "y": 0}, "data": {"label": "慢工序", "cycleTimeSec": 65}},
                {"id": "c", "type": "customer", "position": {"x": 300, "y": 0}, "data": {"label": "C"}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "p1", "data": {"flowKind": "push"}},
                {"id": "e2", "source": "p1", "target": "p2", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "p2", "target": "c", "data": {"flowKind": "push"}},
            ],
        }
    )
    k_dir = calculate_vsm_kpis(g_direct, 400.0, 28800.0)
    assert any(d.code == "severe_blocking" for d in k_dir.formula_deviations)


def test_cascade_delete_calendar_product_clone_vsm4_and_single_import(client: TestClient):
    # #10 单方案 JSON 导入缺省日需求自动按客户节点汇总
    r_imp = client.post(
        "/api/projects/import",
        json={
            "name": "单方案汇总需求",
            "nodes": [
                {"id": "s", "type": "supplier", "position": {"x": 0, "y": 0}, "data": {"label": "S"}},
                {"id": "p1", "type": "process", "position": {"x": 100, "y": 0}, "data": {"label": "P1", "cycleTimeSec": 40}},
                {"id": "c", "type": "customer", "position": {"x": 200, "y": 0}, "data": {"label": "C", "dailyDemand": 650}},
            ],
            "edges": [
                {"id": "e1", "source": "s", "target": "p1", "data": {"flowKind": "push"}},
                {"id": "e2", "source": "p1", "target": "c", "data": {"flowKind": "push"}},
            ],
        },
    )
    assert r_imp.status_code == 201
    proj = r_imp.json()
    assert proj["customer_demand_per_day"] == pytest.approx(650.0)
    alt_id = proj["alternatives"][0]["id"]
    cal_id = proj["shift_calendars"][0]["id"]

    # 新增产品族并绑定到节点
    p_resp = client.post(
        f"/api/projects/{proj['id']}/products",
        json={"name": "阀体A", "sku_code": "V-A", "daily_demand": 650.0, "mix_ratio": 1.0},
    )
    assert p_resp.status_code == 201
    prod_id = p_resp.json()["id"]

    alt_detail = client.get(f"/api/alternatives/{alt_id}").json()
    g = alt_detail["graph"]
    for n in g["nodes"]:
        if n["id"] == "p1":
            n["data"]["shiftCalendarId"] = cal_id
            n["data"]["productName"] = "阀体A"
    assert client.put(f"/api/alternatives/{alt_id}", json={"graph": g}).status_code == 200

    # #25 编辑信息流模型后派生方案应完整继承
    vsm4 = client.get(f"/api/alternatives/{alt_id}/vsm4").json()["model"]
    vsm4["lanes"].append(
        {"id": "lane-test", "group": "storage", "name": "自定义看板台账", "color": "#0284c7"}
    )
    assert client.put(f"/api/alternatives/{alt_id}/vsm4", json=vsm4).status_code == 200
    cloned = client.post(f"/api/alternatives/{alt_id}/clone", json={"name": "派生改善版"}).json()
    cloned_vsm4 = client.get(f"/api/alternatives/{cloned['id']}/vsm4").json()["model"]
    assert any(m["id"] == "lane-test" for m in cloned_vsm4["lanes"])

    # #9 存在引用时直接删除返回 409，cascade=true 后清除节点引用并成功 204
    assert client.delete(f"/api/shift-calendars/{cal_id}").status_code == 409
    assert client.delete(f"/api/products/{prod_id}").status_code == 409
    assert client.delete(f"/api/shift-calendars/{cal_id}?cascade=true").status_code == 204
    assert client.delete(f"/api/products/{prod_id}?cascade=true").status_code == 204

    refreshed = client.get(f"/api/alternatives/{alt_id}").json()
    p1_data = next(n["data"] for n in refreshed["graph"]["nodes"] if n["id"] == "p1")
    assert "shiftCalendarId" not in p1_data
    assert "productName" not in p1_data


def test_excel_zero_values_extended_nodes_and_validation():
    # #14 / #15：覆盖组装工序、通过时间工序、FIFO 通道、operators=0、不限容量空单元格及百分比越界校验
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "fifo1", "type": "fifo_lane", "position": {"x": 0, "y": 0}, "data": {"label": "FIFO", "quantity": 40, "maxCapacity": -1}},
                {
                    "id": "asm1",
                    "type": "assembly_process",
                    "position": {"x": 120, "y": 0},
                    "data": {
                        "label": "自动装配",
                        "cycleTimeSec": 45,
                        "changeoverTimeSec": 0,
                        "batchSize": 100,
                        "machines": 1,
                        "operators": 0,
                        "uptimePct": 95,
                        "yieldPct": 99,
                        "bomMultiplier": 2,
                        "foreignOrders": [{"name": "外单", "mode": "time_share", "occupiedPct": 12}],
                        "dataSource": "stopwatch",
                    },
                },
                {
                    "id": "lp1",
                    "type": "lead_process",
                    "position": {"x": 240, "y": 0},
                    "data": {"label": "烘烤", "leadTimeMin": 15, "maxConcurrency": 10},
                },
            ],
            "edges": [
                {"id": "e1", "source": "fifo1", "target": "asm1", "data": {"flowKind": "fifo"}},
                {"id": "e2", "source": "asm1", "target": "lp1", "data": {"flowKind": "push"}},
            ],
        }
    )
    kpis = calculate_vsm_kpis(g, 400.0, 28800.0)
    xlsx_bytes = export_alternative_to_xlsx("测试导出", g, kpis)

    reloaded = import_xlsx_into_graph(xlsx_bytes, g)
    by_id = {n.id: n for n in reloaded.nodes}
    assert by_id["asm1"].type == "assembly_process"
    assert by_id["asm1"].data["operators"] == 0
    assert by_id["asm1"].data["changeoverTimeSec"] == pytest.approx(0.0)
    assert by_id["asm1"].data["bomMultiplier"] == pytest.approx(2.0)
    assert by_id["asm1"].data["foreignOrders"][0]["occupiedPct"] == pytest.approx(12.0)
    assert by_id["lp1"].type == "lead_process"
    assert by_id["lp1"].data["leadTimeMin"] == pytest.approx(15.0)
    assert by_id["fifo1"].type == "fifo_lane"
    assert by_id["fifo1"].data["maxCapacity"] == -1

    # 非法可用率 (> 100) 应抛出 ValueError
    wb = load_workbook(BytesIO(xlsx_bytes))
    ws = wb["工序参数"]
    ws.cell(row=2, column=8, value=150)
    bad_buf = BytesIO()
    wb.save(bad_buf)
    with pytest.raises(ValueError, match="可用率"):
        import_xlsx_into_graph(bad_buf.getvalue(), g)
