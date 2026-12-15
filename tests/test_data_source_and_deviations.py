"""参数来源标注（系统导出/现场秒表实测/经验估算）与稳态排队/批次公式偏差主动提示测试。"""

from __future__ import annotations

import pytest

from backend.kpi_engine import calculate_vsm_kpis
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph
from backend.sim_engine import run_discrete_simulation


def test_data_source_summary_and_high_changeover_and_overload_deviations():
    prods = [
        ProductOut(id="p1", project_id="pr", name="SKU-A", sku_code="A", daily_demand=240, mix_ratio=0.6),
        ProductOut(id="p2", project_id="pr", name="SKU-B", sku_code="B", daily_demand=160, mix_ratio=0.4),
    ]
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {
                    "id": "sup1",
                    "type": "supplier",
                    "position": {"x": 0, "y": 100},
                    "data": {"label": "供应商", "dataSource": "system_export"},
                },
                {
                    "id": "inv1",
                    "type": "inventory",
                    "position": {"x": 160, "y": 200},
                    "data": {"label": "原料库", "quantity": 400, "dataSource": "estimate"},
                },
                {
                    "id": "proc1",
                    "type": "process",
                    "position": {"x": 340, "y": 200},
                    "data": {
                        "label": "高换型冲压",
                        "cycleTimeSec": 40,
                        "changeoverTimeSec": 1200,
                        "setupMode": "matrix",
                        "setupMatrix": {
                            "SKU-A": {"SKU-B": 1800},
                            "SKU-B": {"SKU-A": 400},
                        },
                        "batchSize": 50,
                        "machines": 1,
                        "uptimePct": 95,
                        "yieldPct": 98,
                        "dataSource": "stopwatch",
                        "dataSourceNote": "秒表连续测 20 模",
                    },
                },
                {
                    "id": "proc2",
                    "type": "process",
                    "position": {"x": 540, "y": 200},
                    "data": {
                        "label": "紧耦合瓶颈焊接",
                        "cycleTimeSec": 78,
                        "changeoverTimeSec": 0,
                        "batchSize": 50,
                        "machines": 1,
                        "uptimePct": 85,
                        "yieldPct": 96,
                        "dataSource": "estimate",
                    },
                },
                {
                    "id": "cust1",
                    "type": "customer",
                    "position": {"x": 760, "y": 100},
                    "data": {"label": "客户", "dataSource": "system_export"},
                },
            ],
            "edges": [
                {"id": "e1", "source": "sup1", "target": "inv1", "data": {"flowKind": "push"}},
                {"id": "e2", "source": "inv1", "target": "proc1", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "proc1", "target": "proc2", "data": {"flowKind": "push"}},
                {"id": "e4", "source": "proc2", "target": "cust1", "data": {"flowKind": "push"}},
            ],
        }
    )

    kpi = calculate_vsm_kpis(g, 400.0, 28800.0, products=prods)
    assert kpi.data_source_summary is not None
    dss = kpi.data_source_summary
    assert dss.system_export_count == 2
    assert dss.stopwatch_count == 1
    assert dss.estimate_count == 2
    assert dss.unset_count == 0
    assert dss.total_nodes == 5
    assert dss.estimate_ratio_pct == pytest.approx(40.0)

    pm1 = next(m for m in kpi.process_metrics if m.node_id == "proc1")
    assert pm1.data_source == "stopwatch"
    assert pm1.data_source_note == "秒表连续测 20 模"

    codes = {d.code for d in kpi.formula_deviations}
    assert "high_changeover_mix" in codes
    assert "non_steady_state" in codes
    assert "severe_blocking" in codes


def test_estimate_heavy_and_des_formula_deviations():
    # 制造强阻塞产线：下游慢速工位(85s)紧接窄 FIFO(2件)阻塞上游快速工位(20s)，且全部参数未标注/估算
    g = VsmGraph.model_validate(
        {
            "nodes": [
                {
                    "id": "p_fast",
                    "type": "process",
                    "position": {"x": 100, "y": 200},
                    "data": {
                        "label": "快节拍前段",
                        "cycleTimeSec": 20,
                        "changeoverTimeSec": 0,
                        "machines": 1,
                        "uptimePct": 100,
                        "yieldPct": 100,
                        "dataSource": "estimate",
                    },
                },
                {
                    "id": "fifo_tight",
                    "type": "fifo_lane",
                    "position": {"x": 300, "y": 200},
                    "data": {
                        "label": "极窄通道",
                        "quantity": 2,
                        "maxCapacity": 2,
                        "dataSource": "estimate",
                    },
                },
                {
                    "id": "p_slow",
                    "type": "process",
                    "position": {"x": 500, "y": 200},
                    "data": {
                        "label": "慢节拍后段",
                        "cycleTimeSec": 85,
                        "changeoverTimeSec": 0,
                        "machines": 1,
                        "uptimePct": 100,
                        "yieldPct": 100,
                    },
                },
                {
                    "id": "cust1",
                    "type": "customer",
                    "position": {"x": 700, "y": 100},
                    "data": {"label": "客户", "dataSource": "estimate"},
                },
            ],
            "edges": [
                {"id": "e1", "source": "p_fast", "target": "fifo_tight", "data": {"flowKind": "fifo"}},
                {"id": "e2", "source": "fifo_tight", "target": "p_slow", "data": {"flowKind": "push"}},
                {"id": "e3", "source": "p_slow", "target": "cust1", "data": {"flowKind": "push"}},
            ],
        }
    )

    kpi = calculate_vsm_kpis(g, 400.0, 28800.0)
    assert kpi.data_source_summary is not None
    assert kpi.data_source_summary.estimate_ratio_pct == pytest.approx(100.0)
    assert any(d.code == "estimate_heavy" for d in kpi.formula_deviations)

    sim = run_discrete_simulation(
        graph=g,
        customer_demand_per_day=400.0,
        available_time_sec_per_day=28800.0,
        config=SimulationConfigIn(
            sim_days=5,
            warmup_days=1,
            replications=1,
            base_seed=42,
            ct_cv=0.05,
            enable_breakdowns=False,
        ),
    )
    sim_codes = {d.code for d in sim.formula_deviations}
    assert "des_severe_blocking" in sim_codes
