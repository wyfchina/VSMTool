"""P1-3 回归：韧性评估的仿真期校验与内核参数透传。

覆盖：
- 预热天数不得 ≥ 仿真总天数；扰动开始日不得 ≥ 仿真总天数（引擎与 API 均拒绝，API 返回 400）；
- 扰动窗口超出仿真期末时被截断，并在结果中通过 disruption_clipped_days 显式标注；
- ct_cv / mttr_min / enable_breakdowns / enable_rework 由请求透传到仿真内核（默认值保持既有口径）；
- 情景落库时保存完整入参（request_json），便于复现。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app import create_app
from backend.db import get_session_factory
from backend.models import ResilienceScenario
from backend.resilience_engine import (
    _clip_disruption,
    run_resilience_analysis,
    validate_resilience_request,
)
from backend.schemas import DisruptionSpec, ResilienceRequest, VsmGraph

AVAIL = 28800.0
DEMAND = 400.0


@pytest.fixture()
def client(tmp_path: Path):
    os.environ["VSMTOOL_DB_PATH"] = str(tmp_path / "test_p1_3.db")
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def sup(nid: str, label: str) -> dict:
    return {
        "id": nid,
        "type": "supplier",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "deliveryFrequencyDays": 1, "batchSize": 400, "reliabilityPct": 100},
    }


def inv(nid: str, label: str, qty: float = 0) -> dict:
    return {
        "id": nid,
        "type": "inventory",
        "position": {"x": 0, "y": 0},
        "data": {"label": label, "productName": label, "quantity": qty, "delayTimeSec": 0},
    }


def proc(nid: str, label: str, ct: float) -> dict:
    return {
        "id": nid,
        "type": "process",
        "position": {"x": 0, "y": 0},
        "data": {
            "label": label,
            "productName": label,
            "isValueAdding": True,
            "cycleTimeSec": ct,
            "changeoverTimeSec": 0,
            "batchSize": 1,
            "transferQuantity": 1,
            "bomMultiplier": 1.0,
            "machines": 1,
            "operators": 0,
            "uptimePct": 100,
            "yieldPct": 100,
            "availabilityBasis": "processing_time",
            "exitStrategy": "first_free",
        },
    }


def cust(nid: str, label: str) -> dict:
    return {"id": nid, "type": "customer", "position": {"x": 0, "y": 0}, "data": {"label": label, "dailyDemand": 0}}


def edge(eid: str, s: str, t: str) -> dict:
    return {"id": eid, "source": s, "target": t, "type": "vsmEdge", "data": {"flowKind": "push"}}


def single_line_graph() -> dict:
    return {
        "nodes": [
            sup("supA", "供应商A"),
            inv("invA", "原料仓"),
            proc("p1", "加工", 60.0),
            inv("invFG", "成品仓"),
            cust("cust", "客户"),
        ],
        "edges": [
            edge("e1", "supA", "invA"),
            edge("e2", "invA", "p1"),
            edge("e3", "p1", "invFG"),
            edge("e4", "invFG", "cust"),
        ],
    }


def disruption(start_day: float = 4.0, duration_days: float = 3.0, target: str = "supA") -> DisruptionSpec:
    return DisruptionSpec(
        disruption_type="supplier_outage",  # type: ignore[arg-type]
        target_node_id=target,
        start_day=start_day,
        duration_days=duration_days,
        severity=1.0,
    )


def make_request(**overrides) -> ResilienceRequest:
    base = dict(
        name="P1-3 校验",
        disruption=disruption(),
        sim_days=10.0,
        warmup_days=2.0,
        replications=1,
        base_seed=42,
    )
    base.update(overrides)
    return ResilienceRequest(**base)


def test_request_validation_rejects_invalid_windows():
    validate_resilience_request(make_request())

    with pytest.raises(ValueError, match="warmup_days"):
        validate_resilience_request(make_request(sim_days=8.0, warmup_days=8.0))
    with pytest.raises(ValueError, match="warmup_days"):
        validate_resilience_request(make_request(sim_days=8.0, warmup_days=12.0))
    with pytest.raises(ValueError, match="start_day"):
        validate_resilience_request(make_request(disruption=disruption(start_day=20.0), sim_days=10.0))

    # 引擎层同样拒绝（防止绕过 API 校验）
    graph = VsmGraph.model_validate(single_line_graph())
    with pytest.raises(ValueError, match="warmup_days"):
        run_resilience_analysis(
            graph=graph,
            customer_demand_per_day=DEMAND,
            available_time_sec_per_day=AVAIL,
            request=make_request(sim_days=8.0, warmup_days=9.0),
        )
    with pytest.raises(ValueError, match="start_day"):
        run_resilience_analysis(
            graph=graph,
            customer_demand_per_day=DEMAND,
            available_time_sec_per_day=AVAIL,
            request=make_request(disruption=disruption(start_day=15.0)),
        )


def test_clip_disruption_reports_clipped_days():
    # 完全落在仿真期内：不截断
    eff, clipped = _clip_disruption(disruption(start_day=2.0, duration_days=3.0), sim_days=10.0)
    assert clipped == 0.0
    assert eff.duration_days == 3.0

    # 超出仿真期末：截断到期末并返回被截断天数
    eff, clipped = _clip_disruption(disruption(start_day=6.0, duration_days=10.0), sim_days=8.0)
    assert clipped == pytest.approx(8.0)
    assert eff.duration_days == pytest.approx(2.0)
    assert eff.start_day == 6.0


def test_clipped_window_is_reported_in_result():
    graph = VsmGraph.model_validate(single_line_graph())
    res = run_resilience_analysis(
        graph=graph,
        customer_demand_per_day=DEMAND,
        available_time_sec_per_day=AVAIL,
        request=make_request(disruption=disruption(start_day=6.0, duration_days=10.0), sim_days=8.0),
    )
    assert res.disruption_clipped_days == pytest.approx(8.0)
    assert len(res.recovery_series) <= 8

    inside = run_resilience_analysis(
        graph=graph,
        customer_demand_per_day=DEMAND,
        available_time_sec_per_day=AVAIL,
        request=make_request(),
    )
    assert inside.disruption_clipped_days == 0.0


def test_sim_params_are_passed_through(monkeypatch):
    import backend.resilience_engine as re_mod

    captured: list = []
    real = re_mod.run_discrete_simulation

    def spy(**kwargs):
        captured.append(kwargs["config"])
        return real(**kwargs)

    monkeypatch.setattr(re_mod, "run_discrete_simulation", spy)

    graph = VsmGraph.model_validate(single_line_graph())
    res = run_resilience_analysis(
        graph=graph,
        customer_demand_per_day=DEMAND,
        available_time_sec_per_day=AVAIL,
        request=make_request(ct_cv=0.25, mttr_min=90.0, enable_breakdowns=False, enable_rework=True),
    )

    assert len(captured) == 2  # 基线 + 受扰
    for cfg in captured:
        assert cfg.ct_cv == pytest.approx(0.25)
        assert cfg.mttr_min == pytest.approx(90.0)
        assert cfg.enable_breakdowns is False
        assert cfg.enable_rework is True
    assert res.disruption_clipped_days == 0.0

    # 默认值保持既有口径
    captured.clear()
    run_resilience_analysis(
        graph=graph,
        customer_demand_per_day=DEMAND,
        available_time_sec_per_day=AVAIL,
        request=make_request(),
    )
    for cfg in captured:
        assert cfg.ct_cv == pytest.approx(0.08)
        assert cfg.mttr_min == pytest.approx(20.0)
        assert cfg.enable_breakdowns is True
        assert cfg.enable_rework is False


def _make_alt(client: TestClient) -> str:
    proj = client.post(
        "/api/projects",
        json={"name": "P1-3 韧性参数", "customer_demand_per_day": DEMAND, "available_time_sec_per_day": AVAIL},
    )
    assert proj.status_code == 201, proj.text
    alt = client.post(
        f"/api/projects/{proj.json()['id']}/alternatives",
        json={"name": "单线方案", "is_main": True, "graph": single_line_graph()},
    )
    assert alt.status_code == 201, alt.text
    return alt.json()["id"]


def _payload(**overrides) -> dict:
    base = {
        "name": "P1-3 场景",
        "disruption": {
            "disruption_type": "supplier_outage",
            "target_node_id": "supA",
            "start_day": 4.0,
            "duration_days": 3.0,
            "severity": 1.0,
        },
        "sim_days": 10.0,
        "warmup_days": 2.0,
        "replications": 1,
        "base_seed": 42,
    }
    base.update(overrides)
    return base


def test_api_rejects_invalid_windows_with_400(client: TestClient):
    alt_id = _make_alt(client)

    r = client.post(f"/api/alternatives/{alt_id}/resilience", json=_payload(sim_days=8.0, warmup_days=8.0))
    assert r.status_code == 400, r.text
    assert "warmup_days" in r.json()["detail"]

    r = client.post(
        f"/api/alternatives/{alt_id}/resilience",
        json=_payload(disruption={**_payload()["disruption"], "start_day": 30.0}),
    )
    assert r.status_code == 400, r.text
    assert "start_day" in r.json()["detail"]

    r = client.post(
        f"/api/alternatives/{alt_id}/resilience/compare-strategies",
        json=_payload(sim_days=8.0, warmup_days=9.0),
    )
    assert r.status_code == 400, r.text


def test_api_accepts_new_params_and_persists_request(client: TestClient):
    alt_id = _make_alt(client)
    r = client.post(
        f"/api/alternatives/{alt_id}/resilience",
        json=_payload(ct_cv=0.2, mttr_min=60.0, enable_breakdowns=False, enable_rework=True),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["result"]["disruption_clipped_days"] == 0.0

    with get_session_factory()() as db:
        rows = db.scalars(select(ResilienceScenario).where(ResilienceScenario.alternative_id == alt_id)).all()
    assert len(rows) == 1
    saved = json.loads(rows[0].request_json)
    assert saved["ct_cv"] == pytest.approx(0.2)
    assert saved["mttr_min"] == pytest.approx(60.0)
    assert saved["enable_breakdowns"] is False
    assert saved["enable_rework"] is True
    assert saved["sim_days"] == pytest.approx(10.0)
