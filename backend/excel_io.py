"""Excel (.xlsx) 导出与导入工具（基于 openpyxl，零新增依赖）。"""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.schemas import Position, VsmGraph, VsmKpiOut, VsmNode

HEADER_FILL = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)


def _style_sheet(ws) -> None:
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"
    for col_idx, col_cells in enumerate(ws.columns, start=1):
        max_len = max(len(str(c.value or "")) for c in col_cells)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 12), 42)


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
        ("理论最大日产能", kpis.theoretical_daily_capacity, "件/天"),
        ("线平衡率", kpis.line_balance_efficiency_pct, "%"),
    ]
    for row in summary_rows:
        ws_kpi.append(list(row))
    _style_sheet(ws_kpi)

    # Sheet 2: 工序参数（支持修改后回导）
    ws_proc = wb.create_sheet("工序参数")
    ws_proc.append(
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
        ]
    )
    metric_by_id = {m.node_id: m for m in kpis.process_metrics}
    for node in graph.nodes:
        if node.type != "process":
            continue
        m = metric_by_id.get(node.id)
        d = node.data
        ws_proc.append(
            [
                node.id,
                d.get("label", node.id),
                d.get("cycleTimeSec", 0),
                d.get("changeoverTimeSec", 0),
                d.get("batchSize", 1),
                d.get("machines", 1),
                d.get("operators", 1),
                d.get("uptimePct", 100),
                d.get("yieldPct", 100),
                m.effective_cycle_sec if m else 0,
                m.load_ratio_pct if m else 0,
                "是" if (m and m.exceeds_takt) else "否",
            ]
        )
    _style_sheet(ws_proc)

    # Sheet 3: 库存与超市（支持修改后回导）
    ws_inv = wb.create_sheet("库存与超市")
    ws_inv.append(["节点ID", "类型", "名称", "当前数量(件)", "容量上限", "安全库存", "看板张数"])
    for node in graph.nodes:
        if node.type not in {"inventory", "supermarket"}:
            continue
        d = node.data
        ws_inv.append(
            [
                node.id,
                node.type,
                d.get("label", node.id),
                d.get("quantity", 0),
                d.get("maxCapacity", 0),
                d.get("safetyStock", 0),
                d.get("kanbanCards", 0),
            ]
        )
    _style_sheet(ws_inv)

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
            payload = {
                "label": str(row[1] or nid),
                "cycleTimeSec": float(row[2] or 0),
                "changeoverTimeSec": float(row[3] or 0),
                "batchSize": max(1.0, float(row[4] or 1)),
                "machines": max(1, int(float(row[5] or 1))),
                "operators": max(0, int(float(row[6] or 1))),
                "uptimePct": float(row[7] or 100),
                "yieldPct": float(row[8] or 100),
            }
            if nid in nodes_by_id:
                nodes_by_id[nid].data.update(payload)
            else:
                nodes_by_id[nid] = VsmNode(
                    id=nid,
                    type="process",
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
            ntype = str(row[1] or "inventory").strip()
            if ntype not in {"inventory", "supermarket"}:
                ntype = "inventory"
            payload = {
                "label": str(row[2] or nid),
                "quantity": max(0.0, float(row[3] or 0)),
                "maxCapacity": max(0.0, float(row[4] or 0)),
                "safetyStock": max(0.0, float(row[5] or 0)),
                "kanbanCards": max(0, int(float(row[6] or 0))),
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
