"""peatbriq-07 争用段：互斥名「仓格倒垛互斥」，双成即红。

争用红：互斥双成。同刻只许一人持锁；败方只留 lost 痕，不得留 won 痕。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend import bin_hold, mutex


def _conn():
    import app as app_mod

    return app_mod.db()


def _traces(conn, actor=None):
    rows = [
        t
        for t in mutex.list_state(conn)["traces"]
        if t["lock_name"] == bin_hold.RESTACK_LOCK
    ]
    if actor is not None:
        rows = [t for t in rows if t["actor"] == actor]
    return rows


def test_互斥不许双成(client):
    """锁争用服务：同刻一持一败，痕迹一 won 一 lost。"""
    conn = _conn()
    assert bin_hold.RESTACK_LOCK == "仓格倒垛互斥"

    won = mutex.acquire(conn, bin_hold.RESTACK_LOCK, "rigger_a")
    assert won["holder"] == "rigger_a"

    with pytest.raises(HTTPException) as ei:
        mutex.acquire(conn, bin_hold.RESTACK_LOCK, "rigger_b")
    assert ei.value.status_code == 409

    held = mutex.require_holder(conn, bin_hold.RESTACK_LOCK, "rigger_a")
    assert held["holder"] == "rigger_a"
    with pytest.raises(HTTPException) as ei2:
        mutex.require_holder(conn, bin_hold.RESTACK_LOCK, "rigger_b")
    assert ei2.value.status_code == 409

    # 非持锁人不得释放。
    with pytest.raises(HTTPException) as ei3:
        mutex.release(conn, bin_hold.RESTACK_LOCK, "rigger_b")
    assert ei3.value.status_code == 403

    # 痕迹：甲一 won，乙一 lost，绝无双 won。
    assert [t["outcome"] for t in _traces(conn, "rigger_a")] == ["won"]
    assert [t["outcome"] for t in _traces(conn, "rigger_b")] == ["lost"]

    assert mutex.release(conn, bin_hold.RESTACK_LOCK, "rigger_a")["ok"]
    # 释锁后乙可再争，先后有序而非双成；释锁即删行，代为新一代起算。
    won_b = mutex.acquire(conn, bin_hold.RESTACK_LOCK, "rigger_b")
    assert won_b["holder"] == "rigger_b"
    assert won_b["generation"] == 1
    assert mutex.release(conn, bin_hold.RESTACK_LOCK, "rigger_b")["ok"]


def test_持锁他方升正即败(双路同格倒垛双登):
    """锁被甲持，乙路升正即 409：草案作废、仓格仍空闲、正式仍为零。"""
    fx = 双路同格倒垛双登
    client, auth = fx["client"], fx["auth"]
    conn = _conn()

    mutex.acquire(conn, bin_hold.RESTACK_LOCK, "rigger_a")
    try:
        lose = client.post(f"/api/restacks/{fx['draft_b']['id']}/promote", headers=fx["hb"])
        assert lose.status_code == 409
        assert "互斥" in lose.json()["detail"]

        rows = client.get("/api/restacks", headers=auth, params={"bin_id": fx["bin_id"]}).json()
        by_code = {r["restack_code"]: r["status"] for r in rows}
        assert by_code["RS-乙-002"] == "作废"
        assert by_code["RS-甲-001"] == "草案"

        b = next(x for x in client.get("/api/bins", headers=auth).json() if x["id"] == fx["bin_id"])
        assert b["status"] == "空闲"
        assert b["occupant_code"] is None
        assert client.get("/api/dashboard", headers=auth).json()["restack"]["official_count"] == 0

        # 乙只留 lost，不留 won。
        assert [t["outcome"] for t in _traces(conn, "rigger_b")] == ["lost"]
    finally:
        mutex.release(conn, bin_hold.RESTACK_LOCK, "rigger_a")

    # 释锁后甲路升正补位：正式唯一，仓格挂胜方。
    win = client.post(f"/api/restacks/{fx['draft_a']['id']}/promote", headers=fx["ha"])
    assert win.status_code == 200, win.text
    dash = client.get("/api/dashboard", headers=auth).json()
    assert dash["restack"]["official_count"] == 1
    b = next(x for x in client.get("/api/bins", headers=auth).json() if x["id"] == fx["bin_id"])
    assert b["occupant_code"] == "RS-甲-001"
    assert "won" in [t["outcome"] for t in _traces(conn, "rigger_a")]
    assert "won" not in [t["outcome"] for t in _traces(conn, "rigger_b")]


def test_同格只许一路升正(双路同格倒垛双登):
    """双路连升：一正一废，互斥痕迹恰一 won 一 lost，锁终须空。"""
    fx = 双路同格倒垛双登
    client, auth = fx["client"], fx["auth"]
    conn = _conn()

    assert client.post(f"/api/restacks/{fx['draft_a']['id']}/promote", headers=fx["ha"]).status_code == 200
    lose = client.post(f"/api/restacks/{fx['draft_b']['id']}/promote", headers=fx["hb"])
    assert lose.status_code == 400

    rows = client.get("/api/restacks", headers=auth, params={"bin_id": fx["bin_id"]}).json()
    assert sum(1 for r in rows if r["status"] == "正式") == 1
    assert sum(1 for r in rows if r["status"] == "作废") == 1

    # 争用痕恰一 won 一 lost：乙的求升在作废闸前止步，不再留痕。
    assert [t["outcome"] for t in _traces(conn, "rigger_a")] == ["won"]
    assert [t["outcome"] for t in _traces(conn, "rigger_b")] == ["lost"]

    # 临界段已出，锁不留持。
    holders = [h for h in mutex.list_state(conn)["holders"] if h["lock_name"] == bin_hold.RESTACK_LOCK]
    assert holders == []
