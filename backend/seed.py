"""内置示范项目种子数据（现状图 As-Is vs 未来图 To-Be）。"""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Alternative, InformationFlowModel, Product, Project, ShiftCalendar
from backend.schemas import VsmGraph
from backend.vsm4_engine import sync_and_score_vsm4


def build_as_is_graph() -> dict:
    """现状图：典型推式制造价值流，焊接工序存在超节拍瓶颈与高在制品堆积。"""
    nodes = [
        {
            "id": "ctrl-erp",
            "type": "control",
            "position": {"x": 840, "y": 30},
            "data": {"label": "生产计划控制 (ERP/MRP)", "systemType": "ERP", "planningHorizon": "周计划 / 日排程"},
        },
        {
            "id": "sup-1",
            "type": "supplier",
            "position": {"x": 38, "y": 150},
            "data": {
                "label": "钢材/电子件供应商",
                "deliveryFrequencyDays": 7,
                "batchSize": 2800,
                "reliabilityPct": 94,
                "dataSource": "system_export",
                "dataSourceNote": "ERP 采购收货统计",
            },
        },
        {
            "id": "inv-raw",
            "type": "inventory",
            "position": {"x": 60, "y": 366},
            "data": {
                "label": "原材料仓",
                "quantity": 1200,
                "maxCapacity": 3000,
                "isFifo": False,
                "dataSource": "system_export",
                "dataSourceNote": "WMS 月初库存台账",
            },
        },
        {
            "id": "proc-stamp",
            "type": "process",
            "position": {"x": 250, "y": 341},
            "data": {
                "label": "冲压成型",
                "cycleTimeSec": 38,
                "changeoverTimeSec": 1800,
                "batchSize": 500,
                "machines": 1,
                "operators": 2,
                "uptimePct": 90,
                "yieldPct": 98,
                "dataSource": "stopwatch",
                "dataSourceNote": "现场秒表抽测 15 模均值",
            },
        },
        {
            "id": "inv-1",
            "type": "inventory",
            "position": {"x": 500, "y": 366},
            "data": {"label": "冲压后缓存", "quantity": 850, "maxCapacity": 1500, "isFifo": False, "dataSource": "estimate", "dataSourceNote": "班组现场目视估点"},
        },
        {
            "id": "proc-weld",
            "type": "process",
            "position": {"x": 680, "y": 341},
            "data": {
                "label": "焊接组装",
                "cycleTimeSec": 62,
                "changeoverTimeSec": 2400,
                "batchSize": 300,
                "machines": 1,
                "operators": 3,
                "uptimePct": 88,
                "yieldPct": 96,
                "dataSource": "stopwatch",
                "dataSourceNote": "现场秒表实测+设备日志",
            },
        },
        {
            "id": "inv-2",
            "type": "inventory",
            "position": {"x": 930, "y": 366},
            "data": {"label": "焊后在制品", "quantity": 960, "maxCapacity": 1500, "isFifo": False, "dataSource": "estimate"},
        },
        {
            "id": "proc-paint",
            "type": "process",
            "position": {"x": 1110, "y": 341},
            "data": {
                "label": "表面喷涂",
                "cycleTimeSec": 45,
                "changeoverTimeSec": 1200,
                "batchSize": 400,
                "machines": 1,
                "operators": 2,
                "uptimePct": 92,
                "yieldPct": 97,
                "dataSource": "system_export",
                "dataSourceNote": "涂装线 MES 节拍记录",
            },
        },
        {
            "id": "inv-3",
            "type": "inventory",
            "position": {"x": 1360, "y": 366},
            "data": {"label": "待检缓冲", "quantity": 420, "maxCapacity": 1000, "isFifo": False, "dataSource": "estimate"},
        },
        {
            "id": "proc-pack",
            "type": "process",
            "position": {"x": 1540, "y": 341},
            "data": {
                "label": "终检包装",
                "cycleTimeSec": 36,
                "changeoverTimeSec": 300,
                "batchSize": 200,
                "machines": 1,
                "operators": 2,
                "uptimePct": 96,
                "yieldPct": 99.5,
                "dataSource": "stopwatch",
            },
        },
        {
            "id": "inv-fg",
            "type": "inventory",
            "position": {"x": 1790, "y": 366},
            "data": {"label": "成品仓", "quantity": 600, "maxCapacity": 1500, "isFifo": False, "dataSource": "system_export"},
        },
        {
            "id": "cust-1",
            "type": "customer",
            "position": {"x": 1768, "y": 150},
            "data": {"label": "整机客户总装厂", "dailyDemand": 400, "shiftCount": 1, "packSize": 40, "dataSource": "system_export"},
        },
    ]

    edges = [
        # 物料流
        {"id": "e-sup-raw", "source": "sup-1", "target": "inv-raw", "type": "vsmEdge", "data": {"flowKind": "transport", "label": "每周卡车送货", "transitDays": 0.5}},
        {"id": "e-raw-stamp", "source": "inv-raw", "target": "proc-stamp", "type": "vsmEdge", "data": {"flowKind": "push", "label": "推式领料"}},
        {"id": "e-stamp-i1", "source": "proc-stamp", "target": "inv-1", "type": "vsmEdge", "data": {"flowKind": "push", "label": "推式流转"}},
        {"id": "e-i1-weld", "source": "inv-1", "target": "proc-weld", "type": "vsmEdge", "data": {"flowKind": "push", "label": ""}},
        {"id": "e-weld-i2", "source": "proc-weld", "target": "inv-2", "type": "vsmEdge", "data": {"flowKind": "push", "label": "推式流转"}},
        {"id": "e-i2-paint", "source": "inv-2", "target": "proc-paint", "type": "vsmEdge", "data": {"flowKind": "push", "label": ""}},
        {"id": "e-paint-i3", "source": "proc-paint", "target": "inv-3", "type": "vsmEdge", "data": {"flowKind": "push", "label": "推式流转"}},
        {"id": "e-i3-pack", "source": "inv-3", "target": "proc-pack", "type": "vsmEdge", "data": {"flowKind": "push", "label": ""}},
        {"id": "e-pack-fg", "source": "proc-pack", "target": "inv-fg", "type": "vsmEdge", "data": {"flowKind": "push", "label": "入库"}},
        {"id": "e-fg-cust", "source": "inv-fg", "target": "cust-1", "type": "vsmEdge", "data": {"flowKind": "transport", "label": "每日发运", "transitDays": 0.25}},
        # 信息流
        {"id": "e-info-cust-erp", "source": "cust-1", "target": "ctrl-erp", "type": "vsmEdge", "data": {"flowKind": "info_electronic", "label": "月预测/周订单 (EDI)"}},
        {"id": "e-info-erp-sup", "source": "ctrl-erp", "target": "sup-1", "type": "vsmEdge", "data": {"flowKind": "info_electronic", "label": "周采购计划"}},
        {"id": "e-info-erp-stamp", "source": "ctrl-erp", "target": "proc-stamp", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "周工单"}},
        {"id": "e-info-erp-weld", "source": "ctrl-erp", "target": "proc-weld", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "周工单"}},
        {"id": "e-info-erp-paint", "source": "ctrl-erp", "target": "proc-paint", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "周工单"}},
        {"id": "e-info-erp-pack", "source": "ctrl-erp", "target": "proc-pack", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "发货排程"}},
    ]
    return {"nodes": nodes, "edges": edges}


def build_to_be_graph() -> dict:
    """未来图：SMED 快速换型 + 焊接去瓶颈 + 超市看板拉动 + 焊涂FIFO连续流。"""
    nodes = [
        {
            "id": "ctrl-erp",
            "type": "control",
            "position": {"x": 910, "y": 30},
            "data": {"label": "均衡排程中心 (ERP/MES)", "systemType": "MES", "planningHorizon": "日均衡拉动 (Heijunka)"},
        },
        {
            "id": "sup-1",
            "type": "supplier",
            "position": {"x": 51, "y": 150},
            "data": {
                "label": "钢材/电子件供应商",
                "deliveryFrequencyDays": 2,
                "batchSize": 800,
                "reliabilityPct": 98,
            },
        },
        {
            "id": "sm-raw",
            "type": "supermarket",
            "position": {"x": 60, "y": 368},
            "data": {
                "label": "原材料超市",
                "quantity": 400,
                "maxCapacity": 800,
                "safetyStock": 160,
                "reorderPoint": 300,
                "kanbanCards": 10,
            },
        },
        {
            "id": "proc-stamp",
            "type": "process",
            "position": {"x": 270, "y": 341},
            "data": {
                "label": "冲压成型 (SMED)",
                "cycleTimeSec": 38,
                "changeoverTimeSec": 600,
                "batchSize": 200,
                "machines": 1,
                "operators": 2,
                "uptimePct": 94,
                "yieldPct": 99,
            },
        },
        {
            "id": "sm-1",
            "type": "supermarket",
            "position": {"x": 530, "y": 368},
            "data": {
                "label": "冲焊拉动超市",
                "quantity": 240,
                "maxCapacity": 400,
                "safetyStock": 80,
                "reorderPoint": 160,
                "kanbanCards": 6,
            },
        },
        {
            "id": "proc-weld",
            "type": "process",
            "position": {"x": 740, "y": 341},
            "data": {
                "label": "焊接组装 (快换+工装优化)",
                "cycleTimeSec": 50,
                "changeoverTimeSec": 600,
                "batchSize": 200,
                "machines": 1,
                "operators": 3,
                "uptimePct": 94,
                "yieldPct": 98.5,
            },
        },
        {
            "id": "inv-fifo",
            "type": "inventory",
            "position": {"x": 1000, "y": 366},
            "data": {"label": "焊涂 FIFO 通道", "quantity": 120, "maxCapacity": 160, "isFifo": True},
        },
        {
            "id": "proc-paint",
            "type": "process",
            "position": {"x": 1190, "y": 341},
            "data": {
                "label": "表面喷涂 (连续流)",
                "cycleTimeSec": 45,
                "changeoverTimeSec": 480,
                "batchSize": 200,
                "machines": 1,
                "operators": 2,
                "uptimePct": 95,
                "yieldPct": 98.5,
            },
        },
        {
            "id": "inv-fifo-2",
            "type": "inventory",
            "position": {"x": 1440, "y": 366},
            "data": {"label": "涂检 FIFO 通道", "quantity": 80, "maxCapacity": 120, "isFifo": True},
        },
        {
            "id": "proc-pack",
            "type": "process",
            "position": {"x": 1630, "y": 341},
            "data": {
                "label": "终检包装 (定拍工序)",
                "cycleTimeSec": 36,
                "changeoverTimeSec": 180,
                "batchSize": 100,
                "machines": 1,
                "operators": 2,
                "uptimePct": 97,
                "yieldPct": 99.8,
            },
        },
        {
            "id": "sm-fg",
            "type": "supermarket",
            "position": {"x": 1890, "y": 368},
            "data": {
                "label": "成品拉动超市",
                "quantity": 200,
                "maxCapacity": 400,
                "safetyStock": 80,
                "reorderPoint": 160,
                "kanbanCards": 5,
            },
        },
        {
            "id": "cust-1",
            "type": "customer",
            "position": {"x": 1881, "y": 150},
            "data": {"label": "整机客户总装厂", "dailyDemand": 400, "shiftCount": 1, "packSize": 40},
        },
    ]

    edges = [
        # 物料流（超市拉动 + FIFO）
        {"id": "e-sup-raw", "source": "sup-1", "target": "sm-raw", "type": "vsmEdge", "data": {"flowKind": "transport", "label": "每2天高频补货", "transitDays": 0.25}},
        {"id": "e-raw-stamp", "source": "sm-raw", "target": "proc-stamp", "type": "vsmEdge", "data": {"flowKind": "pull", "label": "看板拉动"}},
        {"id": "e-stamp-sm1", "source": "proc-stamp", "target": "sm-1", "type": "vsmEdge", "data": {"flowKind": "pull", "label": "按看板补货"}},
        {"id": "e-sm1-weld", "source": "sm-1", "target": "proc-weld", "type": "vsmEdge", "data": {"flowKind": "pull", "label": "取料看板"}},
        {"id": "e-weld-fifo", "source": "proc-weld", "target": "inv-fifo", "type": "vsmEdge", "data": {"flowKind": "fifo", "label": "FIFO 上限160"}},
        {"id": "e-fifo-paint", "source": "inv-fifo", "target": "proc-paint", "type": "vsmEdge", "data": {"flowKind": "fifo", "label": ""}},
        {"id": "e-paint-fifo2", "source": "proc-paint", "target": "inv-fifo-2", "type": "vsmEdge", "data": {"flowKind": "fifo", "label": "FIFO 上限120"}},
        {"id": "e-fifo2-pack", "source": "inv-fifo-2", "target": "proc-pack", "type": "vsmEdge", "data": {"flowKind": "fifo", "label": ""}},
        {"id": "e-pack-fg", "source": "proc-pack", "target": "sm-fg", "type": "vsmEdge", "data": {"flowKind": "pull", "label": "按成品看板补货"}},
        {"id": "e-fg-cust", "source": "sm-fg", "target": "cust-1", "type": "vsmEdge", "data": {"flowKind": "transport", "label": "每日准时发运", "transitDays": 0.25}},
        # 信息流（仅向定拍工序下达指令）
        {"id": "e-info-cust-erp", "source": "cust-1", "target": "ctrl-erp", "type": "vsmEdge", "data": {"flowKind": "info_electronic", "label": "日滚动要货 (EDI)"}},
        {"id": "e-info-erp-sup", "source": "ctrl-erp", "target": "sup-1", "type": "vsmEdge", "data": {"flowKind": "info_electronic", "label": "电子看板补货"}},
        {"id": "e-info-erp-pack", "source": "ctrl-erp", "target": "proc-pack", "type": "vsmEdge", "data": {"flowKind": "info_electronic", "label": "定拍点均衡排程 (MES)"}},
        {"id": "e-info-kb-weld", "source": "proc-weld", "target": "sm-1", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "取料看板"}},
    ]
    return {"nodes": nodes, "edges": edges}


def ensure_seed_data(db: Session) -> None:
    """若数据库为空，自动写入默认示例项目（含现状图与未来图双方案）。"""
    existing = db.scalar(select(Project.id).limit(1))
    if existing is not None:
        return

    project = Project(
        name="精密机电组件制造 · 价值流改善示例",
        description="对标 SimVSM 经典产线案例：对比传统推式排程（现状图）与 SMED + 超市看板拉动（未来图）的前置期、瓶颈与增值比改善。",
        customer_demand_per_day=400.0,
        available_time_sec_per_day=28800.0,
    )
    db.add(project)
    db.flush()

    db.add(
        Product(
            project_id=project.id,
            name="机电驱动总成 A 系列",
            sku_code="MD-A100",
            daily_demand=400.0,
            mix_ratio=1.0,
        )
    )

    alt_as_is = Alternative(
        project_id=project.id,
        name="现状图（As-Is · 推式生产）",
        description="各工序独立按 ERP 周工单推式排程，焊接工序超客户节拍（72s），工序间库存堆积严重。",
        is_main=True,
        sort_index=0,
        customer_demand_per_day=400.0,
        available_time_sec_per_day=28800.0,
        graph_json=json.dumps(build_as_is_graph(), ensure_ascii=False),
    )
    alt_to_be = Alternative(
        project_id=project.id,
        name="未来图（To-Be · 超市拉动 + SMED）",
        description="焊接实施 SMED 与工装优化消除瓶颈，冲焊之间建立超市看板拉动，焊-涂-检建立 FIFO 连续流，定拍工序下沉至终检包装。",
        is_main=False,
        sort_index=1,
        customer_demand_per_day=400.0,
        available_time_sec_per_day=28800.0,
        graph_json=json.dumps(build_to_be_graph(), ensure_ascii=False),
    )
    db.add_all([alt_as_is, alt_to_be])
    db.flush()
    ensure_default_shift_calendars(db, project.id)
    db.commit()


def ensure_default_shift_calendars(db: Session, project_id: str) -> list[ShiftCalendar]:
    """若项目尚无班次日历，自动创建 3 套标准制造班次日历。"""
    existing = list(
        db.scalars(select(ShiftCalendar).where(ShiftCalendar.project_id == project_id)).all()
    )
    if existing:
        return existing

    defaults = [
        ShiftCalendar(
            project_id=project_id,
            name="标准单班制（8h · 5天/周）",
            shifts_json=json.dumps(
                {"workdays_per_week": 5, "shifts": [{"start_hour": 8.0, "end_hour": 16.0}]},
                ensure_ascii=False,
            ),
        ),
        ShiftCalendar(
            project_id=project_id,
            name="双班制（16h · 5天/周）",
            shifts_json=json.dumps(
                {
                    "workdays_per_week": 5,
                    "shifts": [
                        {"start_hour": 6.0, "end_hour": 14.0},
                        {"start_hour": 14.0, "end_hour": 22.0},
                    ],
                },
                ensure_ascii=False,
            ),
        ),
        ShiftCalendar(
            project_id=project_id,
            name="三班连续（24h · 7天/周）",
            shifts_json=json.dumps(
                {
                    "workdays_per_week": 7,
                    "shifts": [
                        {"start_hour": 0.0, "end_hour": 8.0},
                        {"start_hour": 8.0, "end_hour": 16.0},
                        {"start_hour": 16.0, "end_hour": 24.0},
                    ],
                },
                ensure_ascii=False,
            ),
        ),
    ]
    db.add_all(defaults)
    db.commit()
    return defaults



def _build_simvsm_example_graph(
    milling_ct: float,
    milling_shift_id: str,
    note_text: str,
) -> dict:
    """构建 SimVSM 内置 Example Value Stream Map 的中文镜像图谱。"""
    nodes = [
        {
            "id": "ex-pps",
            "type": "control",
            "position": {"x": 860, "y": 30},
            "data": {"label": "PPS 生产计划控制", "systemType": "ERP", "planningHorizon": "日排程 (24h)"},
        },
        {
            "id": "ex-sup",
            "type": "supplier",
            "position": {"x": 60, "y": 40},
            "data": {
                "label": "原材料供应商",
                "productName": "原材料 (Raw_Product)",
                "packagingSize": 720,
                "restockingTimeSec": 3600,
                "restockingTimePerOrder": False,
                "deliveryFrequencyDays": 1.0,
                "batchSize": 720,
                "reliabilityPct": 98,
            },
        },
        {
            "id": "ex-tr-in",
            "type": "transport_node",
            "position": {"x": 65, "y": 210},
            "data": {
                "label": "入厂外部物流",
                "transportationTimeMin": 30,
                "wayBackTimeMin": 30,
                "numberOfTransporters": 1,
                "vehicleCapacity": 1,
                "useLoadingTimeout": True,
                "loadingTimeoutMin": 0,
                "minCarriersForDeparture": -1,
                "exitStrategy": "first_free",
                "transitDays": 0.021,
                "tripsPerDay": 2,
            },
        },
        {
            "id": "ex-proc-gr",
            "type": "process",
            "position": {"x": 50, "y": 410},
            "data": {
                "label": "收货 (Goods_Receiving)",
                "productName": "原材料 (Raw_Product)",
                "isValueAdding": False,
                "cycleTimeSec": 20,
                "changeoverTimeSec": 0,
                "batchSize": 1,
                "transferQuantity": 1,
                "bomMultiplier": 1,
                "machines": 1,
                "operators": 0,
                "uptimePct": 100,
                "yieldPct": 100,
                "availabilityBasis": "processing_time",
                "exitStrategy": "first_free",
                "measurementPoint": "start",
            },
        },
        {
            "id": "ex-inv-raw",
            "type": "inventory",
            "position": {"x": 300, "y": 430},
            "data": {
                "label": "原料仓 (Raw_Parts)",
                "productName": "原材料 (Raw_Product)",
                "quantity": 10,
                "delayTimeSec": 0,
                "maxCapacity": -1,
                "isFifo": False,
            },
        },
        {
            "id": "ex-proc-mill",
            "type": "process",
            "position": {"x": 490, "y": 410},
            "data": {
                "label": "铣削 (Milling)",
                "productName": "半成品 (Semifinished_Product)",
                "isValueAdding": True,
                "cycleTimeSec": milling_ct,
                "changeoverTimeSec": 0,
                "setupMode": "simple",
                "batchSize": 20,
                "transferQuantity": 1,
                "bomMultiplier": 1,
                "machines": 1,
                "operators": 0,
                "uptimePct": 100,
                "yieldPct": 100,
                "availabilityBasis": "processing_time",
                "exitStrategy": "first_free",
                "shiftCalendarId": milling_shift_id,
                "dataSource": "stopwatch",
                "dataSourceNote": "现场秒表 10 件实测",
            },
        },
        {
            "id": "ex-sm-sf1",
            "type": "supermarket",
            "position": {"x": 760, "y": 420},
            "data": {
                "label": "半成品超市 1",
                "productName": "半成品 (Semifinished_Product)",
                "quantity": 800,
                "safetyStock": 200,
                "reorderPoint": 700,
                "maxStock": 900,
                "maxCapacity": 900,
                "kanbanCards": 9,
                "delayTimeSec": 0,
                "stockCheckIntervalSec": 0,
                "dataSource": "system_export",
                "dataSourceNote": "电子看板系统",
            },
        },
        {
            "id": "ex-proc-wash",
            "type": "process",
            "position": {"x": 980, "y": 410},
            "data": {
                "label": "清洗 (Washing)",
                "productName": "半成品 (Semifinished_Product)",
                "isValueAdding": True,
                "cycleTimeSec": 45,
                "changeoverTimeSec": 0,
                "batchSize": 20,
                "transferQuantity": 1,
                "bomMultiplier": 1,
                "machines": 3,
                "operators": 0,
                "uptimePct": 100,
                "yieldPct": 100,
                "availabilityBasis": "processing_time",
                "exitStrategy": "first_free",
                "dataSource": "system_export",
            },
        },
        {
            "id": "ex-inv-sf2",
            "type": "inventory",
            "position": {"x": 1240, "y": 430},
            "data": {
                "label": "清洗后暂存 2",
                "productName": "半成品 (Semifinished_Product)",
                "quantity": 0,
                "delayTimeSec": 0,
                "maxCapacity": -1,
                "isFifo": False,
                "dataSource": "estimate",
            },
        },
        {
            "id": "ex-proc-asm",
            "type": "process",
            "position": {"x": 1430, "y": 410},
            "data": {
                "label": "装配 (Assembling)",
                "productName": "成品 (Finished_Product)",
                "isValueAdding": True,
                "cycleTimeSec": 90,
                "changeoverTimeSec": 0,
                "batchSize": 20,
                "transferQuantity": 1,
                "bomMultiplier": 2,
                "machines": 1,
                "operators": 0,
                "uptimePct": 95,
                "mttrSec": 300,
                "yieldPct": 95,
                "reworkRatePct": 5,
                "scrapRatePct": 0,
                "reworkAtStation": True,
                "minReworkSec": 30,
                "maxReworkSec": 40,
                "availabilityBasis": "processing_time",
                "exitStrategy": "first_free",
                "dataSource": "stopwatch",
                "dataSourceNote": "现场录像计时",
            },
        },
        {
            "id": "ex-inv-fg",
            "type": "inventory",
            "position": {"x": 1690, "y": 430},
            "data": {
                "label": "成品仓 (Finished_Products)",
                "productName": "成品 (Finished_Product)",
                "quantity": 0,
                "delayTimeSec": 0,
                "maxCapacity": -1,
                "isFifo": False,
            },
        },
        {
            "id": "ex-proc-ship",
            "type": "process",
            "position": {"x": 1880, "y": 410},
            "data": {
                "label": "发货 (Shipping)",
                "productName": "成品 (Finished_Product)",
                "isValueAdding": False,
                "cycleTimeSec": 80,
                "changeoverTimeSec": 0,
                "batchSize": 20,
                "transferQuantity": 360,
                "bomMultiplier": 1,
                "machines": 1,
                "operators": 0,
                "uptimePct": 100,
                "yieldPct": 100,
                "availabilityBasis": "processing_time",
                "exitStrategy": "first_free",
                "measurementPoint": "end",
            },
        },
        {
            "id": "ex-tr-out",
            "type": "transport_node",
            "position": {"x": 1900, "y": 210},
            "data": {
                "label": "出厂外部物流",
                "transportationTimeMin": 30,
                "wayBackTimeMin": 30,
                "numberOfTransporters": 1,
                "vehicleCapacity": 1,
                "useLoadingTimeout": True,
                "loadingTimeoutMin": 0,
                "minCarriersForDeparture": -1,
                "exitStrategy": "first_free",
                "transitDays": 0.021,
                "tripsPerDay": 2,
            },
        },
        {
            "id": "ex-cust",
            "type": "customer",
            "position": {"x": 1895, "y": 40},
            "data": {
                "label": "客户 (Customer)",
                "dailyDemand": 864,
                "shiftCount": 3,
                "packSize": 36,
            },
        },
        {
            "id": "ex-kaizen",
            "type": "kaizen",
            "position": {"x": 490, "y": 190},
            "data": {
                "label": "改善诊断",
                "priority": "高",
                "owner": "精益团队",
                "text": note_text,
            },
        },
    ]

    edges = [
        {"id": "ee-1", "source": "ex-sup", "target": "ex-tr-in", "type": "vsmEdge", "data": {"flowKind": "transport", "label": ""}},
        {"id": "ee-2", "source": "ex-tr-in", "target": "ex-proc-gr", "type": "vsmEdge", "data": {"flowKind": "transport", "label": ""}},
        {"id": "ee-3", "source": "ex-proc-gr", "target": "ex-inv-raw", "type": "vsmEdge", "data": {"flowKind": "push", "label": ""}},
        {"id": "ee-4", "source": "ex-inv-raw", "target": "ex-proc-mill", "type": "vsmEdge", "data": {"flowKind": "push", "label": ""}},
        {"id": "ee-5", "source": "ex-proc-mill", "target": "ex-sm-sf1", "type": "vsmEdge", "data": {"flowKind": "push", "label": ""}},
        {"id": "ee-6", "source": "ex-sm-sf1", "target": "ex-proc-wash", "type": "vsmEdge", "data": {"flowKind": "pull", "label": "超市拉动"}},
        {"id": "ee-7", "source": "ex-proc-wash", "target": "ex-inv-sf2", "type": "vsmEdge", "data": {"flowKind": "push", "label": ""}},
        {"id": "ee-8", "source": "ex-inv-sf2", "target": "ex-proc-asm", "type": "vsmEdge", "data": {"flowKind": "push", "label": "2:1 装配"}},
        {"id": "ee-9", "source": "ex-proc-asm", "target": "ex-inv-fg", "type": "vsmEdge", "data": {"flowKind": "push", "label": ""}},
        {"id": "ee-10", "source": "ex-inv-fg", "target": "ex-proc-ship", "type": "vsmEdge", "data": {"flowKind": "push", "label": ""}},
        {"id": "ee-11", "source": "ex-proc-ship", "target": "ex-tr-out", "type": "vsmEdge", "data": {"flowKind": "transport", "label": ""}},
        {"id": "ee-12", "source": "ex-tr-out", "target": "ex-cust", "type": "vsmEdge", "data": {"flowKind": "transport", "label": ""}},
        # 信息流
        {"id": "ee-i1", "source": "ex-cust", "target": "ex-pps", "type": "vsmEdge", "data": {"flowKind": "info_electronic", "label": "客户订单传至 PPS"}},
        {"id": "ee-i2", "source": "ex-pps", "target": "ex-sup", "type": "vsmEdge", "data": {"flowKind": "info_electronic", "label": "采购需求计算与下达"}},
        {"id": "ee-i3", "source": "ex-sm-sf1", "target": "ex-pps", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "超市触发补货信号"}},
        {"id": "ee-i4", "source": "ex-pps", "target": "ex-proc-mill", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "超市触发本地排产"}},
        {"id": "ee-i5", "source": "ex-pps", "target": "ex-proc-wash", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "按订单本地排产"}},
        {"id": "ee-i6", "source": "ex-pps", "target": "ex-proc-asm", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "按订单本地排产"}},
        {"id": "ee-i7", "source": "ex-pps", "target": "ex-proc-ship", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "按订单本地排产"}},
    ]
    return {"nodes": nodes, "edges": edges}


def create_simvsm_example_project(db: Session) -> Project:
    """一键创建对标 SimVSM 内置 Example Value Stream Map 的 3 方案示范项目。"""
    project = Project(
        name="SimVSM 示例价值流图（铣削-清洗-装配）",
        description="还原 SimVSM 官方示例：演示装配 2:1 耗用与铣削 12h 班次叠加形成瓶颈，对比降周期与增班次两套方案。",
        customer_demand_per_day=864.0,
        available_time_sec_per_day=86400.0,
    )
    db.add(project)
    db.flush()

    cal_12h = ShiftCalendar(
        project_id=project.id,
        name="12小时单班制（06:00–18:00）",
        shifts_json=json.dumps(
            {
                "workdays_per_week": 7,
                "active_days": [1, 2, 3, 4, 5, 6, 7],
                "shifts": [{"start_hour": 6.0, "end_hour": 18.0, "pause_minutes": 0.0}],
            },
            ensure_ascii=False,
        ),
    )
    cal_24h = ShiftCalendar(
        project_id=project.id,
        name="24小时连续制（00:00–24:00）",
        shifts_json=json.dumps(
            {
                "workdays_per_week": 7,
                "active_days": [1, 2, 3, 4, 5, 6, 7],
                "shifts": [{"start_hour": 0.0, "end_hour": 24.0, "pause_minutes": 0.0}],
            },
            ensure_ascii=False,
        ),
    )
    db.add_all([cal_12h, cal_24h])
    db.flush()

    db.add_all(
        [
            Product(
                project_id=project.id,
                name="成品 (Finished_Product)",
                sku_code="FP-001",
                daily_demand=864.0,
                mix_ratio=0.5,
            ),
            Product(
                project_id=project.id,
                name="半成品 (Semifinished_Product)",
                sku_code="SF-001",
                daily_demand=1728.0,
                mix_ratio=0.3,
            ),
            Product(
                project_id=project.id,
                name="原材料 (Raw_Product)",
                sku_code="RAW-001",
                daily_demand=1728.0,
                mix_ratio=0.2,
            ),
        ]
    )

    g0 = _build_simvsm_example_graph(
        milling_ct=50.0,
        milling_shift_id=cal_12h.id,
        note_text="现状瓶颈：装配 2:1 放大需求 + 铣削仅 12h 单班，有效节拍仅 25s < 50s 周期",
    )
    g1 = _build_simvsm_example_graph(
        milling_ct=25.0,
        milling_shift_id=cal_12h.id,
        note_text="改善方案一：维持 12h 班次，通过工艺提速将铣削周期由 50s 压缩至 25s",
    )
    g2 = _build_simvsm_example_graph(
        milling_ct=50.0,
        milling_shift_id=cal_24h.id,
        note_text="改善方案二：维持 50s 周期，将铣削班次由 12h 扩充为 24h 连续生产",
    )

    alts = [
        Alternative(
            project_id=project.id,
            name="现状基线（Default）",
            description="铣削 50s 周期 + 12h 单班 + 装配 2:1 耗用，暴露瓶颈与超市解耦效果。",
            is_main=True,
            sort_index=0,
            customer_demand_per_day=864.0,
            available_time_sec_per_day=86400.0,
            graph_json=json.dumps(g0, ensure_ascii=False),
        ),
        Alternative(
            project_id=project.id,
            name="方案一：缩短铣削周期（50s→25s）",
            description="保持 12 小时单班，将铣削 CT 由 50s 降至 25s 消除瓶颈。",
            is_main=False,
            sort_index=1,
            customer_demand_per_day=864.0,
            available_time_sec_per_day=86400.0,
            graph_json=json.dumps(g1, ensure_ascii=False),
        ),
        Alternative(
            project_id=project.id,
            name="方案二：延长铣削工时（12h→24h）",
            description="保持 50s 周期，将铣削班次日历切换至 24 小时连续班制。",
            is_main=False,
            sort_index=2,
            customer_demand_per_day=864.0,
            available_time_sec_per_day=86400.0,
            graph_json=json.dumps(g2, ensure_ascii=False),
        ),
    ]
    db.add_all(alts)
    db.flush()

    v4 = sync_and_score_vsm4(
        alternative_id=alts[0].id,
        graph=VsmGraph.model_validate(g0),
        demand=864.0,
        existing_model=None,
        is_main_baseline=True,
    )
    db.add(
        InformationFlowModel(
            alternative_id=alts[0].id,
            model_json=v4.model.model_dump_json(),
            digital_score=v4.summary.digital_maturity_pct,
        )
    )
    db.commit()
    return project


def build_multiproduct_branch_graph() -> dict:
    """多产品组分流 + FIFO 溢出通道 + 共享机台外部订单占用示例画布。"""
    nodes = [
        {
            "id": "mp-ctrl",
            "type": "control",
            "position": {"x": 680, "y": 20},
            "data": {"label": "生产计划控制 (ERP/MES)", "systemType": "MES", "planningHorizon": "按产品族分流排程"},
        },
        {
            "id": "mp-sup",
            "type": "supplier",
            "position": {"x": 40, "y": 120},
            "data": {
                "label": "原料集中供应商",
                "productName": "Raw_A, Raw_B, Raw_C",
                "deliveryFrequencyDays": 1,
                "batchSize": 1000,
                "reliabilityPct": 98,
                "dataSource": "system_export",
            },
        },
        {
            "id": "mp-recv",
            "type": "process",
            "position": {"x": 40, "y": 300},
            "data": {
                "label": "Receiving (收货)",
                "productName": "Raw_A, Raw_B, Raw_C",
                "isValueAdding": True,
                "cycleTimeSec": 10,
                "changeoverTimeSec": 0,
                "batchSize": 1,
                "machines": 5,
                "operators": 2,
                "uptimePct": 100,
                "yieldPct": 100,
                "exitStrategy": "first_free",
                "productEntries": [
                    {"productName": "Raw_A", "cycleTimeSec": 10, "yieldPct": 100},
                    {"productName": "Raw_B", "cycleTimeSec": 10, "yieldPct": 100},
                    {"productName": "Raw_C", "cycleTimeSec": 10, "yieldPct": 100},
                ],
                "dataSource": "system_export",
            },
        },
        {
            "id": "mp-store-all",
            "type": "inventory",
            "position": {"x": 300, "y": 325},
            "data": {
                "label": "Storage_AllParts",
                "productName": "Raw_A, Raw_B, Raw_C",
                "quantity": 300,
                "maxCapacity": -1,
                "isFifo": False,
                "productEntries": [
                    {"productName": "Raw_A", "quantity": 100},
                    {"productName": "Raw_B", "quantity": 100},
                    {"productName": "Raw_C", "quantity": 100},
                ],
                "dataSource": "system_export",
            },
        },
        {
            "id": "mp-drill",
            "type": "process",
            "position": {"x": 520, "y": 190},
            "data": {
                "label": "Drilling (钻孔)",
                "productName": "Raw_A",
                "isValueAdding": True,
                "cycleTimeSec": 60,
                "changeoverTimeSec": 0,
                "batchSize": 1,
                "machines": 1,
                "operators": 1,
                "uptimePct": 100,
                "yieldPct": 100,
                "exitStrategy": "first_free",
                "productEntries": [{"productName": "Raw_A", "cycleTimeSec": 60, "yieldPct": 100}],
                "dataSource": "stopwatch",
            },
        },
        {
            "id": "mp-store-main",
            "type": "inventory",
            "position": {"x": 770, "y": 215},
            "data": {
                "label": "Storage_Main",
                "productName": "Raw_A",
                "quantity": 120,
                "maxCapacity": -1,
                "productEntries": [{"productName": "Raw_A", "quantity": 120}],
            },
        },
        {
            "id": "mp-coat",
            "type": "process",
            "position": {"x": 970, "y": 190},
            "data": {
                "label": "Coating (涂装)",
                "productName": "Raw_A",
                "isValueAdding": True,
                "cycleTimeSec": 60,
                "changeoverTimeSec": 0,
                "batchSize": 1,
                "machines": 1,
                "operators": 1,
                "uptimePct": 100,
                "yieldPct": 100,
                "exitStrategy": "first_free",
                "productEntries": [{"productName": "Raw_A", "cycleTimeSec": 60, "yieldPct": 100}],
                "dataSource": "stopwatch",
            },
        },
        {
            "id": "mp-conv-mount",
            "type": "fifo_lane",
            "position": {"x": 1230, "y": 215},
            "data": {
                "label": "ConveyorToMounting",
                "productName": "Raw_A",
                "quantity": 0,
                "maxCapacity": 20,
                "isFifo": True,
                "productEntries": [{"productName": "Raw_A", "quantity": 0}],
            },
        },
        {
            "id": "mp-prep1",
            "type": "process",
            "position": {"x": 520, "y": 420},
            "data": {
                "label": "Preparation_1",
                "productName": "Raw_B, Raw_C",
                "isValueAdding": True,
                "cycleTimeSec": 40,
                "changeoverTimeSec": 0,
                "batchSize": 1,
                "machines": 1,
                "operators": 1,
                "uptimePct": 100,
                "yieldPct": 100,
                "exitStrategy": "first_free",
                "productEntries": [
                    {"productName": "Raw_B", "cycleTimeSec": 40, "yieldPct": 100},
                    {"productName": "Raw_C", "cycleTimeSec": 40, "yieldPct": 100},
                ],
                "dataSource": "stopwatch",
            },
        },
        {
            "id": "mp-prep2",
            "type": "process",
            "position": {"x": 760, "y": 420},
            "data": {
                "label": "Preparation_2 (共享)",
                "productName": "Raw_B, Raw_C",
                "isValueAdding": True,
                "cycleTimeSec": 36,
                "changeoverTimeSec": 0,
                "batchSize": 1,
                "machines": 1,
                "operators": 1,
                "uptimePct": 100,
                "yieldPct": 100,
                "exitStrategy": "first_free",
                "productEntries": [
                    {"productName": "Raw_B", "cycleTimeSec": 36, "yieldPct": 100},
                    {"productName": "Raw_C", "cycleTimeSec": 36, "yieldPct": 100},
                ],
                "foreignOrders": [
                    {"name": "外来工单 (其他产品)", "mode": "time_share", "occupiedPct": 25},
                ],
                "dataSource": "system_export",
                "dataSourceNote": "与其他产线共机，占用25%日工时",
            },
        },
        {
            "id": "mp-conv-tunnel",
            "type": "fifo_lane",
            "position": {"x": 1010, "y": 445},
            "data": {
                "label": "ConveyorToTunnel",
                "productName": "Raw_B, Raw_C",
                "quantity": 0,
                "maxCapacity": 20,
                "isFifo": True,
                "exitStrategy": "start_with_1",
                "productEntries": [
                    {"productName": "Raw_B", "quantity": 0},
                    {"productName": "Raw_C", "quantity": 0},
                ],
            },
        },
        {
            "id": "mp-tunnel1",
            "type": "lead_process",
            "position": {"x": 1230, "y": 390},
            "data": {
                "label": "Tunnel_I (主通道)",
                "leadTimeMin": 2,
                "maxConcurrency": 2,
                "isValueAdding": True,
                "productEntries": [
                    {"productName": "Raw_B", "cycleTimeSec": 120, "yieldPct": 100},
                    {"productName": "Raw_C", "cycleTimeSec": 120, "yieldPct": 100},
                ],
            },
        },
        {
            "id": "mp-tunnel2",
            "type": "lead_process",
            "position": {"x": 1230, "y": 530},
            "data": {
                "label": "Tunnel_II (溢出)",
                "leadTimeMin": 2,
                "maxConcurrency": 2,
                "isValueAdding": True,
                "productEntries": [
                    {"productName": "Raw_B", "cycleTimeSec": 120, "yieldPct": 100},
                    {"productName": "Raw_C", "cycleTimeSec": 120, "yieldPct": 100},
                ],
            },
        },
        {
            "id": "mp-fg",
            "type": "inventory",
            "position": {"x": 1490, "y": 325},
            "data": {
                "label": "成品发运仓 (FG_Store)",
                "quantity": 200,
                "maxCapacity": -1,
                "productEntries": [
                    {"productName": "Raw_A", "quantity": 80},
                    {"productName": "Raw_B", "quantity": 60},
                    {"productName": "Raw_C", "quantity": 60},
                ],
            },
        },
        {
            "id": "mp-cust",
            "type": "customer",
            "position": {"x": 1480, "y": 120},
            "data": {"label": "总装客户 (Raw_A/B/C)", "dailyDemand": 1000, "shiftCount": 1, "packSize": 20},
        },
        {
            "id": "mp-note-foreign",
            "type": "kaizen",
            "position": {"x": 755, "y": 640},
            "data": {
                "label": "共享设备：含25%外来工单",
                "priority": "高",
                "text": "Preparation_2 同时承接其他产品订单，挤压本线有效工时（山积图按外部占用段单独列示）",
            },
        },
        {
            "id": "mp-note-overflow",
            "type": "comment",
            "position": {"x": 1010, "y": 640},
            "data": {
                "label": "Tunnel_II 溢出分流",
                "text": "ConveyorToTunnel 设为「从继承者 1 开始」：Tunnel_I 满载(480件/天)后自动溢出到 Tunnel_II",
            },
        },
    ]
    edges = [
        {"id": "mp-e1", "source": "mp-sup", "target": "mp-recv", "type": "vsmEdge", "data": {"flowKind": "transport", "label": "每日供料"}},
        {"id": "mp-e2", "source": "mp-recv", "target": "mp-store-all", "type": "vsmEdge", "data": {"flowKind": "push"}},
        # 上支路：Raw_A
        {"id": "mp-e3", "source": "mp-store-all", "target": "mp-drill", "type": "vsmEdge", "data": {"flowKind": "push", "label": "Raw_A"}},
        {"id": "mp-e4", "source": "mp-drill", "target": "mp-store-main", "type": "vsmEdge", "data": {"flowKind": "push"}},
        {"id": "mp-e5", "source": "mp-store-main", "target": "mp-coat", "type": "vsmEdge", "data": {"flowKind": "push"}},
        {"id": "mp-e6", "source": "mp-coat", "target": "mp-conv-mount", "type": "vsmEdge", "data": {"flowKind": "fifo"}},
        {"id": "mp-e7", "source": "mp-conv-mount", "target": "mp-fg", "type": "vsmEdge", "data": {"flowKind": "push"}},
        # 下支路：Raw_B / Raw_C + Tunnel I/II 溢出
        {"id": "mp-e8", "source": "mp-store-all", "target": "mp-prep1", "type": "vsmEdge", "data": {"flowKind": "push", "label": "Raw_B / Raw_C"}},
        {"id": "mp-e9", "source": "mp-prep1", "target": "mp-prep2", "type": "vsmEdge", "data": {"flowKind": "push"}},
        {"id": "mp-e10", "source": "mp-prep2", "target": "mp-conv-tunnel", "type": "vsmEdge", "data": {"flowKind": "fifo"}},
        {"id": "mp-e11", "source": "mp-conv-tunnel", "target": "mp-tunnel1", "type": "vsmEdge", "data": {"flowKind": "push", "label": "主选 1"}},
        {"id": "mp-e12", "source": "mp-conv-tunnel", "target": "mp-tunnel2", "type": "vsmEdge", "data": {"flowKind": "push", "label": "溢出 2"}},
        {"id": "mp-e13", "source": "mp-tunnel1", "target": "mp-fg", "type": "vsmEdge", "data": {"flowKind": "push"}},
        {"id": "mp-e14", "source": "mp-tunnel2", "target": "mp-fg", "type": "vsmEdge", "data": {"flowKind": "push"}},
        # 发运
        {"id": "mp-e15", "source": "mp-fg", "target": "mp-cust", "type": "vsmEdge", "data": {"flowKind": "transport", "label": "每日发运"}},
        # 信息流
        {"id": "mp-i1", "source": "mp-cust", "target": "mp-ctrl", "type": "vsmEdge", "data": {"flowKind": "info_electronic", "label": "EDI 日订单"}},
        {"id": "mp-i2", "source": "mp-ctrl", "target": "mp-sup", "type": "vsmEdge", "data": {"flowKind": "info_electronic", "label": "MRP 需求"}},
        {"id": "mp-i3", "source": "mp-ctrl", "target": "mp-drill", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "A类工单"}},
        {"id": "mp-i4", "source": "mp-ctrl", "target": "mp-prep1", "type": "vsmEdge", "data": {"flowKind": "info_manual", "label": "B/C类工单"}},
    ]
    return {"nodes": nodes, "edges": edges}


def create_multiproduct_branch_project(db: Session) -> Project:
    """在数据库中一键创建多产品组分流 + 溢出 + 外部占用示范项目。"""
    project = Project(
        name="多产品组分流与溢出示例（Raw_A/B/C）",
        description="示例：Raw_A/B/C 分支路由、节点专属节拍 TT(P)、Tunnel I/II 溢出分流与共享机台外部订单占用。",
        customer_demand_per_day=1000.0,
        available_time_sec_per_day=28800.0,
    )
    db.add(project)
    db.flush()
    ensure_default_shift_calendars(db, project.id)

    db.add_all(
        [
            Product(project_id=project.id, name="Raw_A", sku_code="RAW-A", daily_demand=400.0, mix_ratio=0.4),
            Product(project_id=project.id, name="Raw_B", sku_code="RAW-B", daily_demand=300.0, mix_ratio=0.3),
            Product(project_id=project.id, name="Raw_C", sku_code="RAW-C", daily_demand=300.0, mix_ratio=0.3),
        ]
    )

    g = build_multiproduct_branch_graph()
    alt = Alternative(
        project_id=project.id,
        name="多产品分流基线（Raw_A/B/C）",
        description="上支路专做 Raw_A (TT=72s)，下支路专做 Raw_B/C (TT=48s) 且含 25% 外来工单与 Tunnel_II 溢出。",
        is_main=True,
        sort_index=0,
        customer_demand_per_day=1000.0,
        available_time_sec_per_day=28800.0,
        graph_json=json.dumps(g, ensure_ascii=False),
    )
    db.add(alt)
    db.flush()

    v4 = sync_and_score_vsm4(
        alternative_id=alt.id,
        graph=VsmGraph.model_validate(g),
        demand=1000.0,
        existing_model=None,
        is_main_baseline=True,
    )
    db.add(
        InformationFlowModel(
            alternative_id=alt.id,
            model_json=v4.model.model_dump_json(),
            digital_score=v4.summary.digital_maturity_pct,
        )
    )
    db.commit()
    return project
