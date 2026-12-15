"""VSMTool 后端静态 KPI 引擎、多方案对比、Excel 导入导出与 REST API 测试。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.excel_io import export_alternative_to_xlsx, import_xlsx_into_graph
from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import VsmGraph
from backend.seed import build_as_is_graph, build_to_be_graph


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_vsm.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_kpi_engine_as_is_vs_to_be():
    as_is = VsmGraph.model_validate(build_as_is_graph())
    to_be = VsmGraph.model_validate(build_to_be_graph())

    k_as = calculate_vsm_kpis(as_is, customer_demand_per_day=400.0, available_time_sec_per_day=28800.0)
    k_to = calculate_vsm_kpis(to_be, customer_demand_per_day=400.0, available_time_sec_per_day=28800.0)

    # 客户节拍 = 28800 / 400 = 72s
    assert k_as.takt_time_sec == pytest.approx(72.0)
    assert k_to.takt_time_sec == pytest.approx(72.0)

    # 现状图焊接工序（CT 62s, CO 2400s / 300 = 8s, 可用率 88%, 良率 96%）有效周期 > 72s，应为超节拍瓶颈
    assert k_as.bottleneck_node_id == "proc-weld"
    assert k_as.bottleneck_effective_ct_sec > 72.0
    weld_as = next(p for p in k_as.process_metrics if p.node_id == "proc-weld")
    assert weld_as.exceeds_takt is True

    # 未来图焊接优化后不超节拍，且总前置期与总在制品大幅下降，增值比显著提升
    weld_to = next(p for p in k_to.process_metrics if p.node_id == "proc-weld")
    assert weld_to.exceeds_takt is False
    assert k_to.total_lead_time_days < k_as.total_lead_time_days * 0.4
    assert k_to.total_wip_units < k_as.total_wip_units * 0.4
    assert k_to.va_ratio_pct > k_as.va_ratio_pct * 2.0


def test_excel_roundtrip():
    as_is = VsmGraph.model_validate(build_as_is_graph())
    kpis = calculate_vsm_kpis(as_is, 400.0, 28800.0)
    xlsx_bytes = export_alternative_to_xlsx("现状图", as_is, kpis)
    assert len(xlsx_bytes) > 1000

    reloaded = import_xlsx_into_graph(xlsx_bytes, as_is)
    assert len(reloaded.nodes) == len(as_is.nodes)
    weld = next(n for n in reloaded.nodes if n.id == "proc-weld")
    assert weld.data["cycleTimeSec"] == pytest.approx(62.0)


def test_api_seed_compare_clone_and_export(client: TestClient):
    # 1. 健康检查 & 默认种子项目
    assert client.get("/api/health").status_code == 200
    projects = client.get("/api/projects").json()
    assert len(projects) == 1
    proj = projects[0]
    assert len(proj["alternatives"]) == 2

    alt_as_is_id = proj["alternatives"][0]["id"]
    alt_to_be_id = proj["alternatives"][1]["id"]

    # 2. 获取 KPI
    kpi_resp = client.get(f"/api/alternatives/{alt_as_is_id}/kpis")
    assert kpi_resp.status_code == 200
    assert kpi_resp.json()["bottleneck_node_id"] == "proc-weld"

    # 3. 多方案对比
    cmp_resp = client.post(f"/api/projects/{proj['id']}/compare", json={"baseline_id": alt_as_is_id})
    assert cmp_resp.status_code == 200
    cmp_data = cmp_resp.json()
    assert cmp_data["baseline_id"] == alt_as_is_id
    to_be_item = next(i for i in cmp_data["items"] if i["alternative_id"] == alt_to_be_id)
    assert to_be_item["lead_time_reduction_pct"] > 60.0
    assert to_be_item["wip_reduction_pct"] > 60.0

    # 4. 克隆方案并修改
    clone_resp = client.post(
        f"/api/alternatives/{alt_to_be_id}/clone",
        json={"name": "未来图 B（扩产版）", "description": "测试克隆"},
    )
    assert clone_resp.status_code == 201
    cloned_id = clone_resp.json()["id"]

    upd_resp = client.put(
        f"/api/alternatives/{cloned_id}",
        json={"customer_demand_per_day": 500.0},
    )
    assert upd_resp.status_code == 200
    assert upd_resp.json()["customer_demand_per_day"] == 500.0

    # 5. Excel 导出与导入
    xlsx_resp = client.get(f"/api/alternatives/{alt_as_is_id}/export/excel")
    assert xlsx_resp.status_code == 200
    assert len(xlsx_resp.content) > 1000

    imp_resp = client.post(
        f"/api/alternatives/{cloned_id}/import/excel",
        files={"file": ("test.xlsx", xlsx_resp.content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert imp_resp.status_code == 200

    # 6. 删除克隆方案
    del_resp = client.delete(f"/api/alternatives/{cloned_id}")
    assert del_resp.status_code == 204


def test_disconnected_nodes_excluded_from_timeline_and_kpis():
    base_data = build_as_is_graph()
    base_graph = VsmGraph.model_validate(base_data)
    base_kpis = calculate_vsm_kpis(base_graph, 400.0, 28800.0)

    # 追加未连入物料流的孤立新工序、孤立库存，以及仅连入信息流的新工序
    extended = build_as_is_graph()
    extended["nodes"].extend(
        [
            {
                "id": "proc-orphan",
                "type": "process",
                "position": {"x": 800, "y": 580},
                "data": {"label": "新工序", "cycleTimeSec": 45, "operators": 1, "machines": 1},
            },
            {
                "id": "inv-orphan",
                "type": "inventory",
                "position": {"x": 1000, "y": 580},
                "data": {"label": "孤立库存", "quantity": 500},
            },
        ]
    )
    extended["edges"].append(
        {
            "id": "e-info-orphan",
            "source": "ctrl-erp",
            "target": "proc-orphan",
            "type": "vsmEdge",
            "data": {"flowKind": "info_manual", "label": "工单"},
        }
    )

    orphan_graph = VsmGraph.model_validate(extended)
    orphan_kpis = calculate_vsm_kpis(orphan_graph, 400.0, 28800.0)

    assert orphan_kpis.total_va_sec == pytest.approx(base_kpis.total_va_sec)
    assert orphan_kpis.total_nva_sec == pytest.approx(base_kpis.total_nva_sec)
    assert orphan_kpis.total_wip_units == pytest.approx(base_kpis.total_wip_units)
    assert orphan_kpis.process_count == base_kpis.process_count
    assert orphan_kpis.inventory_count == base_kpis.inventory_count
    assert [m.node_id for m in orphan_kpis.process_metrics] == [
        m.node_id for m in base_kpis.process_metrics
    ]
    assert [s.id for s in orphan_kpis.timeline_segments] == [
        s.id for s in base_kpis.timeline_segments
    ]

    # 连入物料流后应立即进入时序图与工序统计
    extended["edges"].append(
        {
            "id": "e-pack-orphan",
            "source": "proc-pack",
            "target": "proc-orphan",
            "type": "vsmEdge",
            "data": {"flowKind": "push", "label": "推式"},
        }
    )
    connected_kpis = calculate_vsm_kpis(VsmGraph.model_validate(extended), 400.0, 28800.0)
    assert any(m.node_id == "proc-orphan" for m in connected_kpis.process_metrics)
    assert len(connected_kpis.stream_timelines) == 2
    assert any(
        s.id == "proc-orphan"
        for st in connected_kpis.stream_timelines
        for s in st.segments
    )


def test_multi_supplier_parallel_and_converging_timelines():
    # 场景 1：两个并行独立供应商各自连接外部物流运输（30 分钟 = 0.0625 天）
    parallel_graph = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "sup-a", "type": "supplier", "position": {"x": 80, "y": 80}, "data": {"label": "新供应商"}},
                {
                    "id": "tr-a",
                    "type": "transport_node",
                    "position": {"x": 360, "y": 80},
                    "data": {"label": "外部物流运输", "transportationTimeMin": 30},
                },
                {"id": "sup-b", "type": "supplier", "position": {"x": 80, "y": 280}, "data": {"label": "新供应商"}},
                {
                    "id": "tr-b",
                    "type": "transport_node",
                    "position": {"x": 360, "y": 280},
                    "data": {"label": "外部物流运输", "transportationTimeMin": 30},
                },
            ],
            "edges": [
                {"id": "e-a", "source": "sup-a", "target": "tr-a", "data": {"flowKind": "transport"}},
                {"id": "e-b", "source": "sup-b", "target": "tr-b", "data": {"flowKind": "transport"}},
            ],
        }
    )
    kpi_par = calculate_vsm_kpis(parallel_graph, 400.0, 28800.0)
    assert len(kpi_par.stream_timelines) == 2
    assert [st.segments[0].id for st in kpi_par.stream_timelines] == ["tr-a", "tr-b"]
    assert kpi_par.stream_timelines[0].is_critical is True
    assert kpi_par.stream_timelines[1].is_critical is False
    for st in kpi_par.stream_timelines:
        assert st.total_lead_time_days == pytest.approx(1800.0 / 28800.0, abs=1e-3)
    # 总览 PLT 按关键路径取值，不将两条并行供应商路径累加为 0.125 天
    assert kpi_par.total_lead_time_days == pytest.approx(1800.0 / 28800.0, abs=1e-3)

    # 场景 2：双供应商支路汇入共享组装工序 → 共享成品仓 → 客户
    converge_graph = VsmGraph.model_validate(
        {
            "nodes": [
                {"id": "s1", "type": "supplier", "position": {"x": 40, "y": 80}, "data": {"label": "主材供应商"}},
                {"id": "inv1", "type": "inventory", "position": {"x": 220, "y": 80}, "data": {"label": "主材库", "quantity": 800}},
                {"id": "s2", "type": "supplier", "position": {"x": 40, "y": 280}, "data": {"label": "辅材供应商"}},
                {"id": "inv2", "type": "inventory", "position": {"x": 220, "y": 280}, "data": {"label": "辅材库", "quantity": 400}},
                {
                    "id": "asm",
                    "type": "assembly_process",
                    "position": {"x": 460, "y": 180},
                    "data": {"label": "总装", "cycleTimeSec": 45, "bomMultiplier": 1, "isValueAdding": True},
                },
                {"id": "inv-fg", "type": "inventory", "position": {"x": 680, "y": 180}, "data": {"label": "成品仓", "quantity": 200}},
                {"id": "cust", "type": "customer", "position": {"x": 900, "y": 180}, "data": {"label": "客户"}},
            ],
            "edges": [
                {"id": "e1", "source": "s1", "target": "inv1", "data": {"flowKind": "push"}},
                {"id": "e2", "source": "inv1", "target": "asm", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "s2", "target": "inv2", "data": {"flowKind": "push"}},
                {"id": "e4", "source": "inv2", "target": "asm", "data": {"flowKind": "push"}},
                {"id": "e5", "source": "asm", "target": "inv-fg", "data": {"flowKind": "push"}},
                {"id": "e6", "source": "inv-fg", "target": "cust", "data": {"flowKind": "push"}},
            ],
        }
    )
    kpi_conv = calculate_vsm_kpis(converge_graph, 400.0, 28800.0)
    assert len(kpi_conv.stream_timelines) == 2
    st_long, st_short = kpi_conv.stream_timelines
    assert st_long.is_critical is True
    assert st_short.is_critical is False
    # 关键路径总前置期 = (800/400 + 200/400) 天 + 45s = 2.5 天 + 45s，而非两条支路直接叠加
    expected_long_days = 2.5 + 45.0 / 28800.0
    assert st_long.total_lead_time_days == pytest.approx(expected_long_days, abs=1e-3)
    assert kpi_conv.total_lead_time_days == pytest.approx(expected_long_days, abs=1e-3)
    # 全图共享库存（800 + 400 + 200 = 1400）仅计一次，不重复累计成品仓
    assert kpi_conv.total_wip_units == pytest.approx(1400.0)
