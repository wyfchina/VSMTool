"""Excel (.xlsx) 导出与导入工具（基于 openpyxl）。"""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.schemas import Position, VsmGraph, VsmKpiOut, VsmNode

HEADER_FILL = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)

PROCESS_NODE_TYPES = {"process", "assembly_process", "lead_process"}
BUFFER_NODE_TYPES = {"inventory", "supermarket", "fifo_lane"}
VALID_DATA_SOURCES = {"system_export", "stopwatch", "estimate"}


def _opt_float(val: object, default: float) -> float:
    if val is None or (isinstance(val, str) and not val.strip()):
        return default
    return float(val)  # type: ignore[arg-type]


def _opt_int(val: object, default: int) -> int:
    if val is None or (isinstance(val, str) and not val.strip()):
        return default
    return int(round(float(val)))  # type: ignore[arg-type]


def _style_sheet(ws) -> None:
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"
    for col_idx, col_cells in enumerate(ws.columns, start=1):
        max_len = max(len(str(c.value or "")) for c in col_cells)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 12), 42)


def write_process_sheet(ws, graph: VsmGraph, kpis: VsmKpiOut | None = None) -> None:
    """写入标准 18 列「工序参数」工作表（与 import_xlsx_into_graph 严格对齐）。"""
    ws.append(
        [
            "节点ID",
            "工序名称",
            "周期时间CT(秒)",
            "换型时间CO(秒)",
            "生产批量",
            "并行机台数",
            "操作人数",
            "可用率(%)",
            "良率(%)",
            "有效周期(秒)",
            "节拍负荷率(%)",
            "是否超节拍",
            "节点类型",
            "BOM倍率",
            "外部占用(%)",
            "通过时间(分)",
            "数据来源",
            "来源备注",
        ]
    )
    metric_by_id = {m.node_id: m for m in kpis.process_metrics} if kpis else {}
    for node in graph.nodes:
        if node.type not in PROCESS_NODE_TYPES:
            continue
        m = metric_by_id.get(node.id)
        d = node.data
        raw_foreign = d.get("foreignOrders")
        time_share_pct = 0.0
        if isinstance(raw_foreign, list):
            for r in raw_foreign:
                if isinstance(r, dict) and r.get("mode") == "time_share":
                    time_share_pct += max(0.0, _opt_float(r.get("occupiedPct"), 0.0))
        if time_share_pct <= 0 and m:
            time_share_pct = m.foreign_load_pct

        lead_min: object = ""
        if node.type == "lead_process":
            raw_lt_min = d.get("leadTimeMin")
            if raw_lt_min is not None:
                lead_min = _opt_float(raw_lt_min, 0.0)
            else:
                lead_min = round(_opt_float(d.get("leadTimeSec"), 0.0) / 60.0, 2)

        default_bom = 2 if node.type == "assembly_process" else 1
        ws.append(
            [
                node.id,
                d.get("label", node.id),
                d.get("cycleTimeSec", 0) if node.type != "lead_process" else 0,
                d.get("changeoverTimeSec", 0) if node.type != "lead_process" else 0,
                d.get("batchSize", 1) if node.type != "lead_process" else 1,
                d.get("machines", 1) if node.type != "lead_process" else d.get("maxConcurrency", 20),
                d.get("operators", 1) if node.type != "lead_process" else 0,
                d.get("uptimePct", 100),
                d.get("yieldPct", 100),
                m.effective_cycle_sec if m else 0,
                m.load_ratio_pct if m else 0,
                "是" if (m and m.exceeds_takt) else "否",
                node.type,
                d.get("bomMultiplier", default_bom),
                round(time_share_pct, 2),
                lead_min,
                d.get("dataSource", ""),
                d.get("dataSourceNote", ""),
            ]
        )
    _style_sheet(ws)


def write_buffer_sheet(ws, graph: VsmGraph) -> None:
    """写入标准 7 列「库存与超市」工作表（与 import_xlsx_into_graph 严格对齐）。"""
    ws.append(["节点ID", "类型", "名称", "当前数量(件)", "容量上限", "安全库存", "看板张数"])
    for node in graph.nodes:
        if node.type not in BUFFER_NODE_TYPES:
            continue
        d = node.data
        raw_cap = d.get("maxCapacity")
        cap_cell: object = "" if (raw_cap is None or _opt_float(raw_cap, -1.0) <= 0) else raw_cap
        ws.append(
            [
                node.id,
                node.type,
                d.get("label", node.id),
                d.get("quantity", 0),
                cap_cell,
                d.get("safetyStock", 0),
                d.get("kanbanCards", 0),
            ]
        )
    _style_sheet(ws)


def export_alternative_to_xlsx(alt_name: str, graph: VsmGraph, kpis: VsmKpiOut) -> bytes:
    """将方案的 KPI 概览、工序参数、库存与超市、连线明细导出为多 Sheet Excel 文件。"""
    wb = Workbook()

    # Sheet 1: 概览 KPI
    ws_kpi = wb.active
    ws_kpi.title = "概览KPI"
    ws_kpi.append(["指标名称", "数值", "单位"])
    summary_rows = [
        ("方案名称", alt_name, "-"),
        ("日客户需求量", kpis.customer_demand_per_day, "件/天"),
        ("日有效工作时间", kpis.available_time_sec_per_day, "秒/天"),
        ("客户节拍 (Takt Time)", kpis.takt_time_sec, "秒/件"),
        ("总增值时间 (VA)", kpis.total_va_sec, "秒"),
        ("总非增值时间 (NVA)", kpis.total_nva_sec, "秒"),
        ("总生产前置期 (PLT)", kpis.total_lead_time_days, "天"),
        ("增值比 (VA%)", kpis.va_ratio_pct, "%"),
        ("总在制品库存 (WIP)", kpis.total_wip_units, "件"),
        ("总操作人数", kpis.total_operators, "人"),
        ("瓶颈工序", kpis.bottleneck_label or "-", "-"),
        ("瓶颈有效周期", kpis.bottleneck_effective_ct_sec, "秒/件"),
        ("可交付量（按当前需求结构）", kpis.theoretical_daily_capacity, "件/天"),
        ("需求满足率", kpis.takt_attainment_pct, "%"),
        ("设备理论总产能（诊断，不限品种）", kpis.unconstrained_daily_capacity, "件/天"),
        ("线平衡率", kpis.line_balance_efficiency_pct, "%"),
    ]
    for row in summary_rows:
        ws_kpi.append(list(row))
    if kpis.product_capacity:
        ws_kpi.append([])
        ws_kpi.append(["品种", "日需求(件/天)", "可交付量(件/天)", "满足率(%)", "缺口(件/天)", "瓶颈节点"])
        for p in kpis.product_capacity:
            ws_kpi.append(
                [
                    p.product_name,
                    p.daily_demand,
                    p.attainable,
                    p.fill_rate_pct,
                    p.gap,
                    "、".join(p.binding_labels) or (p.note or "-"),
                ]
            )
    _style_sheet(ws_kpi)

    # Sheet 2: 工序参数
    ws_proc = wb.create_sheet("工序参数")
    write_process_sheet(ws_proc, graph, kpis)

    # Sheet 3: 库存与超市
    ws_inv = wb.create_sheet("库存与超市")
    write_buffer_sheet(ws_inv, graph)

    # Sheet 4: 连线明细
    ws_edge = wb.create_sheet("连线明细")
    ws_edge.append(["连线ID", "起点ID", "终点ID", "流向类型", "标签", "在途天数"])
    for edge in graph.edges:
        d = edge.data
        ws_edge.append(
            [
                edge.id,
                edge.source,
                edge.target,
                d.get("flowKind", "push"),
                d.get("label", ""),
                d.get("transitDays", 0),
            ]
        )
    _style_sheet(ws_edge)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_xlsx_into_graph(xlsx_bytes: bytes, base_graph: VsmGraph) -> VsmGraph:
    """读取 Excel 中的「工序参数」与「库存与超市」Sheet，增量更新或新增节点。"""
    wb = load_workbook(BytesIO(xlsx_bytes), data_only=True)
    nodes_by_id = {n.id: n.model_copy(deep=True) for n in base_graph.nodes}
    ordered_ids = [n.id for n in base_graph.nodes]

    if "工序参数" in wb.sheetnames:
        ws = wb["工序参数"]
        for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=1):
            if not row or not row[0]:
                continue
            nid = str(row[0]).strip()
            existing = nodes_by_id.get(nid)

            raw_type = str(row[12]).strip() if len(row) > 12 and row[12] else ""
            if raw_type in PROCESS_NODE_TYPES:
                ntype = raw_type
            elif existing and existing.type in PROCESS_NODE_TYPES:
                ntype = existing.type
            else:
                ntype = "process"

            uptime = _opt_float(row[7] if len(row) > 7 else None, 100.0)
            yld = _opt_float(row[8] if len(row) > 8 else None, 100.0)
            if not (0.0 < uptime <= 100.0):
                raise ValueError(f"工序参数第 {row_idx + 1} 行设备可用率必须位于 (0, 100] 区间，当前为 {uptime}")
            if not (0.0 < yld <= 100.0):
                raise ValueError(f"工序参数第 {row_idx + 1} 行良率必须位于 (0, 100] 区间，当前为 {yld}")

            label_val = str(row[1]).strip() if len(row) > 1 and row[1] not in (None, "") else nid
            if ntype == "lead_process":
                payload: dict[str, object] = {
                    "label": label_val,
                    "maxConcurrency": max(1, _opt_int(row[5] if len(row) > 5 else None, 20)),
                }
                if len(row) > 15 and row[15] is not None and str(row[15]).strip() != "":
                    payload["leadTimeMin"] = max(0.0, _opt_float(row[15], 0.0))
            else:
                payload = {
                    "label": label_val,
                    "cycleTimeSec": max(0.0, _opt_float(row[2] if len(row) > 2 else None, 0.0)),
                    "changeoverTimeSec": max(0.0, _opt_float(row[3] if len(row) > 3 else None, 0.0)),
                    "batchSize": max(1.0, _opt_float(row[4] if len(row) > 4 else None, 1.0)),
                    "machines": max(1, _opt_int(row[5] if len(row) > 5 else None, 1)),
                    "operators": max(0, _opt_int(row[6] if len(row) > 6 else None, 1)),
                    "uptimePct": uptime,
                    "yieldPct": yld,
                }

            if len(row) > 13 and row[13] is not None and str(row[13]).strip() != "":
                payload["bomMultiplier"] = max(0.1, _opt_float(row[13], 1.0))

            if len(row) > 14 and row[14] is not None and str(row[14]).strip() != "":
                occ_pct = min(99.0, max(0.0, _opt_float(row[14], 0.0)))
                if occ_pct > 0:
                    payload["foreignOrders"] = [
                        {"name": "外部订单占用", "mode": "time_share", "occupiedPct": occ_pct}
                    ]
                elif existing and isinstance(existing.data.get("foreignOrders"), list):
                    kept_foreign = [
                        r
                        for r in existing.data["foreignOrders"]
                        if isinstance(r, dict) and r.get("mode") != "time_share"
                    ]
                    payload["foreignOrders"] = kept_foreign

            if len(row) > 16 and row[16] is not None:
                ds_val = str(row[16]).strip()
                if ds_val in VALID_DATA_SOURCES:
                    payload["dataSource"] = ds_val
            if len(row) > 17 and row[17] is not None:
                payload["dataSourceNote"] = str(row[17]).strip()

            if existing is not None:
                existing.type = ntype  # type: ignore[assignment]
                existing.data.update(payload)
            else:
                nodes_by_id[nid] = VsmNode(
                    id=nid,
                    type=ntype,  # type: ignore[assignment]
                    position=Position(x=160 + row_idx * 240, y=320),
                    data=payload,
                )
                ordered_ids.append(nid)

    if "库存与超市" in wb.sheetnames:
        ws = wb["库存与超市"]
        for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=1):
            if not row or not row[0]:
                continue
            nid = str(row[0]).strip()
            raw_btype = str(row[1] or "inventory").strip() if len(row) > 1 else "inventory"
            ntype = raw_btype if raw_btype in BUFFER_NODE_TYPES else "inventory"
            raw_cap = row[4] if len(row) > 4 else None
            if raw_cap is None or (isinstance(raw_cap, str) and not raw_cap.strip()):
                max_cap = -1.0
            else:
                parsed_cap = float(raw_cap)
                max_cap = -1.0 if parsed_cap <= 0 else parsed_cap

            payload = {
                "label": str(row[2]).strip() if len(row) > 2 and row[2] not in (None, "") else nid,
                "quantity": max(0.0, _opt_float(row[3] if len(row) > 3 else None, 0.0)),
                "maxCapacity": max_cap,
                "safetyStock": max(0.0, _opt_float(row[5] if len(row) > 5 else None, 0.0)),
                "kanbanCards": max(0, _opt_int(row[6] if len(row) > 6 else None, 0)),
            }
            if nid in nodes_by_id:
                nodes_by_id[nid].type = ntype  # type: ignore[assignment]
                nodes_by_id[nid].data.update(payload)
            else:
                nodes_by_id[nid] = VsmNode(
                    id=nid,
                    type=ntype,  # type: ignore[assignment]
                    position=Position(x=120 + row_idx * 220, y=480),
                    data=payload,
                )
                ordered_ids.append(nid)

    return VsmGraph(
        nodes=[nodes_by_id[nid] for nid in ordered_ids],
        edges=[e.model_copy(deep=True) for e in base_graph.edges],
    )
