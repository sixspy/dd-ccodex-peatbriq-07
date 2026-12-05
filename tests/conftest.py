"""测试夹具：独立临时库。"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_peatbriq.db"
    monkeypatch.setenv("PEATBRIQ_DB", str(db_path))
    import app as app_mod
    import backend.identity as identity

    app_mod._CONN = None
    identity._TOKENS.clear()
    with TestClient(app_mod.app) as c:
        yield c
    app_mod._CONN = None
    identity._TOKENS.clear()


@pytest.fixture()
def auth(client):
    r = client.post("/api/login", json={"login_name": "briquer", "password": "peat-demo"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _login(client, login_name):
    r = client.post("/api/login", json={"login_name": login_name, "password": "peat-demo"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _prep_stubs(client, auth):
    assert (
        client.patch(
            "/api/stubs/moisture",
            headers=auth,
            json={"linked": True, "last_pct": 24.5},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            "/api/stubs/calorimeter",
            headers=auth,
            json={"linked": True, "last_mj_kg": 19.2},
        ).status_code
        == 200
    )


def _earn_formal_cert(client, auth):
    """走主链路挣一张正式热值证：采掘 → 晾晒 → 机次结批 → 出证。"""
    _prep_stubs(client, auth)
    reg = client.post(
        "/api/ledgers",
        headers=auth,
        json={"ledger_code": "CL-F07", "pit_id": 2, "wet_tons": 12.0, "fibre_grade": "藓丘"},
    )
    assert reg.status_code == 200, reg.text
    rack = client.post(
        "/api/racks",
        headers=auth,
        json={"rack_code": "DR-F07", "drying_mode": "棚内翻晒", "ledger_ids": [reg.json()["id"]], "note": ""},
    )
    assert rack.status_code == 200, rack.text
    rack_id = rack.json()["id"]
    assert client.post(
        "/api/dry-readings", headers=auth, json={"rack_id": rack_id, "use_stub": True}
    ).status_code == 200
    assert client.post(f"/api/racks/{rack_id}/close", headers=auth).status_code == 200
    shift = client.post(
        "/api/shifts",
        headers=auth,
        json={"shift_code": "SH-F07", "machine_id": 1, "rack_ids": [rack_id], "brick_plan": 400, "note": ""},
    )
    assert shift.status_code == 200, shift.text
    shift_id = shift.json()["id"]
    assert client.patch(
        f"/api/shifts/{shift_id}/bricks", headers=auth, json={"brick_count": 420}
    ).status_code == 200
    assert client.post(
        "/api/cal-samples", headers=auth, json={"shift_id": shift_id, "moisture_pct": 22.0, "use_stub": True}
    ).status_code == 200
    assert client.post(f"/api/shifts/{shift_id}/batch", headers=auth).status_code == 200
    cert = client.post(
        "/api/certs",
        headers=auth,
        json={"cert_code": "CF-F07", "shift_id": shift_id, "as_shadow": False},
    )
    assert cert.status_code == 200, cert.text
    return cert.json()["id"]


@pytest.fixture()
def 双路同格倒垛双登(client, auth):
    """夹具「双路同格倒垛双登」：两路司索同抢一仓格，双草案已登未升正。

    源垛备 40 吨，目标垛空；甲乙两路各挂 12 吨草案于同一空闲仓格。
    裁决前：仓格空闲、正式倒垛为零——败方栏升正前须静。
    """
    ha = _login(client, "rigger_a")
    hb = _login(client, "rigger_b")
    cert_id = _earn_formal_cert(client, auth)

    dst = client.post(
        "/api/stacks",
        headers=auth,
        json={"stack_code": "ST-倒垛目标", "yard_slot": "四号封存", "cap_tons": 400},
    )
    assert dst.status_code == 200, dst.text
    to_stack_id = dst.json()["id"]

    from_stack_id = 1  # 种子垛 ST-一号
    intake = client.post(
        "/api/intakes",
        headers=auth,
        json={
            "intake_code": "IN-F07",
            "stack_id": from_stack_id,
            "cert_id": cert_id,
            "tons_in": 40.0,
            "as_shadow": False,
        },
    )
    assert intake.status_code == 200, intake.text

    bins = client.get("/api/bins", headers=auth).json()
    free = [b for b in bins if b["status"] == "空闲"]
    assert free, "须有空闲仓格"
    bin_id = free[0]["id"]

    tons = 12.0
    draft_a = client.post(
        "/api/restacks",
        headers=ha,
        json={
            "restack_code": "RS-甲-001",
            "bin_id": bin_id,
            "from_stack_id": from_stack_id,
            "to_stack_id": to_stack_id,
            "tons": tons,
            "lane": "甲",
        },
    )
    assert draft_a.status_code == 200, draft_a.text
    draft_b = client.post(
        "/api/restacks",
        headers=hb,
        json={
            "restack_code": "RS-乙-002",
            "bin_id": bin_id,
            "from_stack_id": from_stack_id,
            "to_stack_id": to_stack_id,
            "tons": tons,
            "lane": "乙",
        },
    )
    assert draft_b.status_code == 200, draft_b.text

    return {
        "client": client,
        "auth": auth,
        "ha": ha,
        "hb": hb,
        "bin_id": bin_id,
        "from_stack_id": from_stack_id,
        "to_stack_id": to_stack_id,
        "tons": tons,
        "draft_a": draft_a.json(),
        "draft_b": draft_b.json(),
    }