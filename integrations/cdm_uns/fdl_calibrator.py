"""VSMTool 模式 B（消费实绩）：只读拉取 CDM_UNS FDL 实绩校准统计并生成差异预览。

严禁写回 VSMTool SQLite 数据库；所有输出均标记为只读建议预览。
"""

from __future__ import annotations

from typing import Any

from sc_cdm_core import (
    CdmUnsReadonlyClient,
    ExternalIdLookup,
    extract_fdl_bucket_metrics,
)


def pull_fdl_calibration_preview(
    client: CdmUnsReadonlyClient,
    *,
    external_id_maps: list[dict[str, Any]],
    window_start: str,
    window_end: str,
    role_id: str | None = None,
    operation_def_id: str | None = None,
    current_nodes: list[dict[str, Any]] | None = None,
    allow_non_production: bool = False,
) -> dict[str, Any]:
    """只读拉取 FDL 校准包，反查 VSMTool 节点 ID，并保留设备级换型桶。"""
    lookup = ExternalIdLookup.from_records(external_id_maps)
    feed = client.fetch_fdl_calibration(
        window_start=window_start,
        window_end=window_end,
        role_id=role_id,
        operation_def_id=operation_def_id,
        allow_non_production=allow_non_production,
    )

    nodes_by_id = {
        str(n["id"]): n
        for n in (current_nodes or [])
        if isinstance(n, dict) and n.get("id")
    }

    def _resolve_vsm_node(kind: str, obj_id: str | None) -> str | None:
        if not obj_id:
            return None
        for rec in lookup.to_records():
            target = rec["targetRef"]
            if target["kind"] == kind and target["id"] == obj_id:
                ext_id = rec["externalId"]
                for prefix in ("op:", "role:", "node:"):
                    if ext_id.startswith(prefix):
                        return ext_id[len(prefix) :]
                return ext_id
        return None

    buckets = feed.get("buckets") or feed.get("operationStats") or []
    device_level_changeovers: list[dict[str, Any]] = []
    role_level_unassigned_buckets: list[dict[str, Any]] = []
    node_calibration_proposals: list[dict[str, Any]] = []

    for bucket in buckets:
        if not isinstance(bucket, dict):
            continue
        b_op_id = bucket.get("operationDefId")
        b_role_id = bucket.get("roleId")
        metrics = extract_fdl_bucket_metrics(bucket, feed)
        if b_op_id is None:
            if metrics["isDeviceLevelChangeover"]:
                device_level_changeovers.append(
                    {
                        "roleId": b_role_id,
                        "vsmNodeId": _resolve_vsm_node("ManufacturingRole", b_role_id),
                        "changeoverAvgSec": metrics["changeoverAvgSec"],
                        "changeoverCount": metrics["changeoverCount"],
                        "unitMode": metrics["unitMode"],
                        "rawBucket": bucket,
                    }
                )
            else:
                role_level_unassigned_buckets.append(
                    {
                        "roleId": b_role_id,
                        "vsmNodeId": _resolve_vsm_node("ManufacturingRole", b_role_id),
                        "unitMode": metrics["unitMode"],
                        "yieldRate": metrics["yieldRate"],
                        "yieldBasis": metrics["yieldBasis"],
                        "yieldSampleCount": metrics["yieldSampleCount"],
                        "rawBucket": bucket,
                    }
                )
            continue

        vsm_node_id = _resolve_vsm_node("OperationDefinition", b_op_id) or _resolve_vsm_node(
            "ManufacturingRole", b_role_id
        )
        node_data = (nodes_by_id.get(vsm_node_id) or {}).get("data") or {}
        measured_ct = metrics["cycleTimeAvgSec"]
        measured_co = metrics["changeoverAvgSec"]
        measured_yield = metrics["yieldRate"]
        proposal: dict[str, Any] = {
            "vsmNodeId": vsm_node_id,
            "operationDefId": b_op_id,
            "roleId": b_role_id,
            "authorityStatus": "candidate_not_approved",
            "measured": {
                "cycleTimeAvgSec": measured_ct,
                "cycleTimeSampleCount": metrics["cycleTimeSampleCount"],
                "changeoverAvgSec": measured_co,
                "changeoverCount": metrics["changeoverCount"],
                "yieldRate": measured_yield,
                "yieldBasis": metrics["yieldBasis"],
                "yieldSampleCount": metrics["yieldSampleCount"],
                "yieldCalibrated": metrics["yieldCalibrated"],
                "mtbfSec": metrics["mtbfSec"],
                "mttrSec": metrics["mttrSec"],
            },
            "current": {
                "cycleTimeSec": node_data.get("cycleTimeSec"),
                "changeoverTimeSec": node_data.get("changeoverTimeSec"),
                "yieldPct": node_data.get("yieldPct"),
            },
            "deltas": {},
        }
        if measured_ct is not None and node_data.get("cycleTimeSec") is not None:
            proposal["deltas"]["cycleTimeSec"] = round(
                float(measured_ct) - float(node_data["cycleTimeSec"]), 4
            )
        if measured_co is not None and node_data.get("changeoverTimeSec") is not None:
            proposal["deltas"]["changeoverTimeSec"] = round(
                float(measured_co) - float(node_data["changeoverTimeSec"]), 4
            )
        if measured_yield is not None and node_data.get("yieldPct") is not None:
            proposal["deltas"]["yieldPct"] = round(
                float(measured_yield) * 100.0 - float(node_data["yieldPct"]), 4
            )
        node_calibration_proposals.append(proposal)

    return {
        "readOnly": True,
        "windowStart": window_start,
        "windowEnd": window_end,
        "allowNonProduction": allow_non_production,
        "nodeCalibrationProposals": node_calibration_proposals,
        "deviceLevelChangeovers": device_level_changeovers,
        "roleLevelUnassignedBuckets": role_level_unassigned_buckets,
        "rawFeedSummary": {
            "calibrationVersion": feed.get("calibrationFeedVersion")
            or feed.get("calibrationVersion")
            or feed.get("schemaVersion"),
            "bucketCount": len(buckets),
            "excludedNonProductionCount": (
                (feed.get("dataQualitySummary") or {}).get("excludedNonProductionCount")
                if isinstance(feed.get("dataQualitySummary"), dict)
                else feed.get("excludedNonProductionCount")
            ),
        },
    }
