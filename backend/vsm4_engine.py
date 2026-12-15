"""VSM 4.0 信息流泳道矩阵同步与数字化成熟度评估引擎（对标 SimVSM 信息流图）。"""

from __future__ import annotations

from backend.kpi_engine import _to_float, _to_int
from backend.schemas import (
    Vsm4Attribute,
    Vsm4Column,
    Vsm4DiagramModel,
    Vsm4DiagramOut,
    Vsm4Lane,
    Vsm4LaneGroup,
    Vsm4Link,
    Vsm4SummaryOut,
    VsmGraph,
    VsmNode,
)

DEFAULT_LANE_GROUPS: list[Vsm4LaneGroup] = [
    Vsm4LaneGroup(id="storage", name="存储介质", color="#cbd5e1", line_style="solid"),
    Vsm4LaneGroup(id="usage", name="信息用途", color="#cbd5e1", line_style="dashed"),
]

DEFAULT_LANES: list[Vsm4Lane] = [
    # 存储介质（Storage medium）
    Vsm4Lane(id="lane-paper", group="storage", name="纸张", color="#a63a2a", is_analog_waste=True),
    Vsm4Lane(id="lane-staff", group="storage", name="员工 / 口头", color="#a63a2a", is_analog_waste=True),
    Vsm4Lane(id="lane-kanban", group="storage", name="看板卡 / FIFO", color="#ffffff", is_analog_waste=False),
    Vsm4Lane(id="lane-erp", group="storage", name="ERP / MES 系统", color="#ffffff", is_analog_waste=False),
    Vsm4Lane(id="lane-excel", group="storage", name="Excel", color="#ffffff", is_analog_waste=False),
    # 使用用途（Usage）
    Vsm4Lane(id="lane-shopfloor", group="usage", name="车间管理", color="#e59a24", is_analog_waste=False),
    Vsm4Lane(id="lane-process", group="usage", name="流程控制", color="#e59a24", is_analog_waste=False),
    Vsm4Lane(id="lane-quality", group="usage", name="质量管理 / 资格认证", color="#e59a24", is_analog_waste=False),
]

RECORDING_SCORE = {
    "d": 1.0,   # 数字采集
    "s": 0.9,   # 自动采集
    "a": 0.45,  # 模拟信号
    "m": 0.25,  # 人工录入
    "n": 0.0,   # 未定义
}


def _fmt_sec(sec: float) -> str:
    if sec <= 0:
        return "-"
    if sec >= 60:
        mins = sec / 60.0
        return f"{mins:.1f} min" if mins % 1 else f"{int(mins)} min"
    return f"{int(round(sec))} s"


def _default_attributes_for_node(node: VsmNode, demand: float) -> list[Vsm4Attribute]:
    d = node.data or {}
    if node.type in {"process", "assembly_process"}:
        ct = _to_float(d.get("cycleTimeSec"), 0.0)
        co = _to_float(d.get("changeoverTimeSec"), 0.0)
        up = _to_float(d.get("uptimePct"), 100.0)
        yld = _to_float(d.get("yieldPct"), 100.0)
        oee = up * yld / 100.0
        return [
            Vsm4Attribute(key="order", label="订单", frequency="a", recording_type="m", actual_value="-"),
            Vsm4Attribute(key="setup", label="设置时间", frequency="a", recording_type="m", actual_value=_fmt_sec(co)),
            Vsm4Attribute(key="ct", label="周期时间", frequency="d", recording_type="m", actual_value=_fmt_sec(ct)),
            Vsm4Attribute(key="avail", label="可用性", frequency="n", recording_type="n", actual_value=f"{up:.0f}%"),
            Vsm4Attribute(key="yield_out", label="产量", frequency="n", recording_type="n", actual_value=f"{yld:.0f}%"),
            Vsm4Attribute(key="downtime", label="停机时间", frequency="n", recording_type="n", actual_value="-"),
            Vsm4Attribute(key="kss", label="KSS填充水平", frequency="w", recording_type="n", actual_value="-"),
            Vsm4Attribute(key="oee", label="OEE", frequency="w", recording_type="m", actual_value=f"{oee:.0f}%"),
        ]
    if node.type == "lead_process":
        lt_min = _to_float(d.get("leadTimeMin"), 0.0)
        return [
            Vsm4Attribute(key="order", label="订单", frequency="a", recording_type="m", actual_value="-"),
            Vsm4Attribute(key="ct", label="通过时间", frequency="d", recording_type="m", actual_value=_fmt_sec(lt_min * 60.0)),
        ]
    qty = _to_float(d.get("quantity"), 0.0)
    turnover = (demand * 30.0 / qty) if qty > 0 else 0.0
    attrs = [
        Vsm4Attribute(key="inv", label="库存", frequency="d", recording_type="m", actual_value=f"{int(round(qty))} 件"),
        Vsm4Attribute(
            key="turnover",
            label="库存周转率",
            frequency="w",
            recording_type="n",
            actual_value=f"{turnover:.1f}/月" if turnover > 0 else "-",
        ),
    ]
    if node.type == "supermarket":
        kb = _to_int(d.get("kanbanCards"), 0)
        attrs.append(
            Vsm4Attribute(
                key="po",
                label="采购/看板订单",
                frequency="b",
                recording_type="d",
                actual_value=f"{kb} 卡" if kb > 0 else "-",
            )
        )
    return attrs


def _seed_initial_links(columns: list[Vsm4Column], is_main_baseline: bool) -> list[Vsm4Link]:
    """为首次打开 VSM 4.0 视图的方案生成贴合现状/未来图特征的初始信息流连线。"""
    links: list[Vsm4Link] = []
    for col in columns:
        if col.node_type in {"process", "assembly_process", "lead_process"}:
            if is_main_baseline:
                # 现状图：工单纸质下发，生产记录人工填 Excel/纸质，质量人工记录
                # 线型语义：存储介质（storage）为实线 solid，信息用途（usage）为虚线 dashed
                links.extend(
                    [
                        Vsm4Link(id=f"lk-{col.node_id}-ord", node_id=col.node_id, attr_key="order", lane_id="lane-paper", direction="input", style="solid"),
                        Vsm4Link(id=f"lk-{col.node_id}-ct", node_id=col.node_id, attr_key="ct", lane_id="lane-excel", direction="output", style="solid"),
                        Vsm4Link(id=f"lk-{col.node_id}-oee", node_id=col.node_id, attr_key="oee", lane_id="lane-quality", direction="output", style="dashed"),
                    ]
                )
            else:
                # 未来图：ERP/MES 下发，周期自动数字采集并同步至流程控制
                for attr in col.attributes:
                    if attr.key in {"order", "ct", "avail", "oee"}:
                        attr.recording_type = "d" if attr.key in {"order", "ct"} else "s"
                        attr.frequency = "b" if attr.key == "order" else "h"
                links.extend(
                    [
                        Vsm4Link(id=f"lk-{col.node_id}-ord", node_id=col.node_id, attr_key="order", lane_id="lane-erp", direction="input", style="solid"),
                        Vsm4Link(id=f"lk-{col.node_id}-ct", node_id=col.node_id, attr_key="ct", lane_id="lane-process", direction="output", style="dashed"),
                        Vsm4Link(id=f"lk-{col.node_id}-oee", node_id=col.node_id, attr_key="oee", lane_id="lane-shopfloor", direction="output", style="dashed"),
                    ]
                )
        elif col.node_type == "supermarket":
            links.extend(
                [
                    Vsm4Link(id=f"lk-{col.node_id}-inv", node_id=col.node_id, attr_key="inv", lane_id="lane-kanban", direction="output", style="solid"),
                    Vsm4Link(id=f"lk-{col.node_id}-po", node_id=col.node_id, attr_key="po", lane_id="lane-erp", direction="input", style="solid"),
                ]
            )
        elif col.node_type == "inventory" and is_main_baseline:
            links.append(
                Vsm4Link(id=f"lk-{col.node_id}-inv", node_id=col.node_id, attr_key="inv", lane_id="lane-excel", direction="output", style="solid")
            )
    return links


def sync_and_score_vsm4(
    alternative_id: str,
    graph: VsmGraph,
    demand: float,
    existing_model: Vsm4DiagramModel | None,
    is_main_baseline: bool = True,
) -> Vsm4DiagramOut:
    """将主图全部工序/库存/超市按画布 (X, Y) 坐标同步为 VSM 4.0 列结构，并计算数字化成熟度与模拟浪费。"""
    target_types = {"process", "assembly_process", "lead_process", "inventory", "supermarket", "fifo_lane"}
    target_nodes = sorted(
        (n for n in graph.nodes if n.type in target_types),
        key=lambda n: (round(float(n.position.x), 1), round(float(n.position.y), 1), n.id),
    )

    lane_groups = (
        [g.model_copy(deep=True) for g in existing_model.lane_groups]
        if existing_model and existing_model.lane_groups
        else [g.model_copy(deep=True) for g in DEFAULT_LANE_GROUPS]
    )
    group_map = {g.id: g for g in lane_groups}

    lanes = (
        [lane.model_copy(deep=True) for lane in existing_model.lanes]
        if existing_model and existing_model.lanes
        else [lane.model_copy(deep=True) for lane in DEFAULT_LANES]
    )
    for ln in lanes:
        if ln.group not in group_map:
            fallback = Vsm4LaneGroup(
                id=ln.group,
                name="信息用途" if ln.group == "usage" else ("存储介质" if ln.group == "storage" else ln.group),
                color="#cbd5e1",
                line_style="dashed" if ln.group == "usage" else "solid",
            )
            lane_groups.append(fallback)
            group_map[ln.group] = fallback
    lane_map = {ln.id: ln for ln in lanes}

    existing_cols = (
        {c.node_id: c for c in existing_model.columns} if existing_model else {}
    )
    synced_cols: list[Vsm4Column] = []

    for node in target_nodes:
        d = node.data or {}
        label = str(d.get("label") or node.id)
        defaults = _default_attributes_for_node(node, demand)
        default_val_by_key = {a.key: a.actual_value for a in defaults}

        prev = existing_cols.get(node.id)
        if prev and prev.node_type == node.type:
            # P1-5 / P1-6：保留用户在 VSM 4.0 内维护的人员/班次与属性顺序/增删/隐藏/实测值
            preserved_attrs: list[Vsm4Attribute] = []
            for pa in prev.attributes:
                preserved_val = (
                    pa.actual_value
                    if (pa.actual_value is not None and str(pa.actual_value).strip() != "")
                    else default_val_by_key.get(pa.key, "-")
                )
                preserved_attrs.append(
                    Vsm4Attribute(
                        key=pa.key,
                        label=pa.label,
                        label_en=pa.label_en,
                        frequency=pa.frequency,
                        recording_type=pa.recording_type,
                        actual_value=preserved_val,
                        hidden=pa.hidden,
                    )
                )
            synced_cols.append(
                Vsm4Column(
                    node_id=node.id,
                    label=label,
                    node_type=node.type,
                    operators=prev.operators,
                    shifts=prev.shifts,
                    comment=prev.comment,
                    attributes=preserved_attrs,
                )
            )
        else:
            synced_cols.append(
                Vsm4Column(
                    node_id=node.id,
                    label=label,
                    node_type=node.type,
                    operators=(
                        _to_int(d.get("operators"), 1)
                        if node.type in {"process", "assembly_process"}
                        else 0
                    ),
                    shifts=1,
                    comment="",
                    attributes=defaults,
                )
            )

    valid_attr_keys_by_node = {
        c.node_id: {a.key for a in c.attributes} for c in synced_cols
    }
    if existing_model is not None and (existing_model.links or existing_model.columns):
        links = []
        seen_dir_keys: set[tuple[str, str, str, str]] = set()
        for lk in existing_model.links:
            valid_keys = valid_attr_keys_by_node.get(lk.node_id)
            if not valid_keys or lk.attr_key not in valid_keys or lk.lane_id not in lane_map:
                continue
            dedup_key = (lk.node_id, lk.attr_key, lk.lane_id, lk.direction)
            if dedup_key in seen_dir_keys:
                continue
            seen_dir_keys.add(dedup_key)
            grp = group_map.get(lane_map[lk.lane_id].group)
            norm_style = grp.line_style if grp else "solid"
            links.append(lk.model_copy(update={"style": norm_style}))
    else:
        links = _seed_initial_links(synced_cols, is_main_baseline=is_main_baseline)

    # 评分统计（隐藏属性不计入考核分母，删除属性连线已在上面过滤）
    all_attrs = [a for c in synced_cols for a in c.attributes if not a.hidden]
    total_kpis = len(all_attrs)
    recorded = [a for a in all_attrs if a.recording_type != "n"]
    digital_kpis = sum(1 for a in all_attrs if a.recording_type in {"d", "s"})
    manual_kpis = sum(1 for a in all_attrs if a.recording_type in {"m", "a"})

    storage_links = [
        lk
        for lk in links
        if (ln := lane_map.get(lk.lane_id))
        and (ln.group == "storage" or (group_map.get(ln.group) and group_map[ln.group].line_style == "solid"))
    ]
    analog_waste_links = [
        lk for lk in storage_links if lane_map[lk.lane_id].is_analog_waste
    ]
    analog_waste_count = len(analog_waste_links)
    analog_waste_pct = (
        (analog_waste_count / len(storage_links)) * 100.0 if storage_links else 0.0
    )

    if total_kpis > 0:
        raw_score = sum(RECORDING_SCORE.get(a.recording_type, 0.0) for a in all_attrs) / total_kpis
        # 存在纸张/口头等模拟介质会扣减成熟度分值
        penalty = min(0.25, analog_waste_pct / 100.0 * 0.25)
        digital_maturity_pct = max(0.0, min(100.0, (raw_score - penalty * 0.5) * 100.0))
    else:
        digital_maturity_pct = 0.0

    findings: list[str] = []
    if analog_waste_count > 0:
        findings.append(
            f"存在 {analog_waste_count} 处高风险模拟介质传输（纸张/人工口头，占存储介质连线的 {analog_waste_pct:.1f}%），建议替换为电子看板或 MES/ERP 同步。"
        )
    if manual_kpis > digital_kpis and total_kpis > 0:
        findings.append(
            f"人工/模拟采集指标（{manual_kpis} 项）多于自动/数字采集（{digital_kpis} 项），存在二次录入与信息延迟风险。"
        )
    unconnected_cols = [
        c.label for c in synced_cols if not any(lk.node_id == c.node_id for lk in links)
    ]
    if unconnected_cols:
        findings.append(
            f"节点「{'、'.join(unconnected_cols[:3])}」尚未建立任何信息流连接，信息流闭环不完整。"
        )
    if not findings and total_kpis > 0:
        findings.append("关键工序与缓冲信息流闭环完整，未发现纸张/人工模拟传递断点。")

    model = Vsm4DiagramModel(lane_groups=lane_groups, lanes=lanes, columns=synced_cols, links=links)
    summary = Vsm4SummaryOut(
        digital_maturity_pct=round(digital_maturity_pct, 1),
        analog_waste_count=analog_waste_count,
        analog_waste_pct=round(analog_waste_pct, 1),
        total_kpis=total_kpis,
        recorded_kpis=len(recorded),
        digital_kpis=digital_kpis,
        manual_kpis=manual_kpis,
        risk_findings=findings,
    )
    return Vsm4DiagramOut(alternative_id=alternative_id, model=model, summary=summary)
