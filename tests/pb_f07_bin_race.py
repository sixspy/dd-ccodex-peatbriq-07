"""peatbriq-07 主链路：同仓格双路抢倒垛登记。

口径（乙案）：两路草案并行入匣，正式倒垛只在胜方升正时改写一次。
甲红：败方仍增正式倒垛。总览红：总览假双登。
"""
from __future__ import annotations


def _restacks(client, auth, bin_id):
    return client.get("/api/restacks", headers=auth, params={"bin_id": bin_id}).json()


def _bin(client, auth, bin_id):
    bins = client.get("/api/bins", headers=auth).json()
    return next(b for b in bins if b["id"] == bin_id)


def _stack(client, auth, stack_id):
    stacks = client.get("/api/stacks", headers=auth).json()
    return next(s for s in stacks if s["id"] == stack_id)


def test_双登未裁仓格须静(双路同格倒垛双登):
    """草案匣并行：双草案已登，仓格空闲、正式为零、垛吨未动。"""
    fx = 双路同格倒垛双登
    client, auth = fx["client"], fx["auth"]

    rows = _restacks(client, auth, fx["bin_id"])
    assert len(rows) == 2
    assert {r["status"] for r in rows} == {"草案"}
    assert {r["lane"] for r in rows} == {"甲", "乙"}

    b = _bin(client, auth, fx["bin_id"])
    assert b["status"] == "空闲"
    assert b["occupant_code"] is None

    assert float(_stack(client, auth, fx["from_stack_id"])["remain_tons"]) == 40.0
    assert float(_stack(client, auth, fx["to_stack_id"])["remain_tons"]) == 0.0

    dash = client.get("/api/dashboard", headers=auth).json()
    assert dash["restack"]["official_count"] == 0
    assert dash["restack"]["draft_count"] == 2


def test_胜方升正败方作废正式唯一(双路同格倒垛双登):
    """升正裁决：胜方正式、败方作废，仓格占用与垛吨搬移只落一次。"""
    fx = 双路同格倒垛双登
    client, auth = fx["client"], fx["auth"]
    tons = fx["tons"]

    win = client.post(f"/api/restacks/{fx['draft_a']['id']}/promote", headers=fx["ha"])
    assert win.status_code == 200, win.text
    assert win.json()["status"] == "正式"
    assert win.json()["promoted_at"]

    rows = _restacks(client, auth, fx["bin_id"])
    by_code = {r["restack_code"]: r for r in rows}
    assert by_code["RS-甲-001"]["status"] == "正式"
    assert by_code["RS-乙-002"]["status"] == "作废"
    assert sum(1 for r in rows if r["status"] == "正式") == 1

    b = _bin(client, auth, fx["bin_id"])
    assert b["status"] == "占用"
    assert b["occupant_code"] == "RS-甲-001"
    assert b["occupant_lane"] == "甲"
    assert float(b["occupant_tons"]) == tons

    # 垛吨搬移恰好一次：源垛 40-12，目标垛 0+12，不得双份。
    assert float(_stack(client, auth, fx["from_stack_id"])["remain_tons"]) == 40.0 - tons
    assert float(_stack(client, auth, fx["to_stack_id"])["remain_tons"]) == tons

    # 总览不双登：正式倒垛只数胜方一单。
    dash = client.get("/api/dashboard", headers=auth).json()
    assert dash["restack"]["official_count"] == 1
    assert dash["restack"]["official_tons"] == tons
    assert dash["restack"]["draft_count"] == 0
    assert dash["restack"]["void_count"] == 1

    # 争用痕：胜方 won、败方 lost，各留一道。
    traces = client.get("/api/mutex", headers=auth).json()["traces"]
    f07 = [t for t in traces if t["lock_name"] == "仓格倒垛互斥"]
    assert [t["outcome"] for t in f07 if t["actor"] == "rigger_a"] == ["won"]
    assert [t["outcome"] for t in f07 if t["actor"] == "rigger_b"] == ["lost"]

    journal = client.get("/api/journal", headers=auth).json()
    promotes = [j for j in journal if j["verb"] == "restack.promote"]
    assert len(promotes) == 1


def test_败方再升正不得增正式倒垛(双路同格倒垛双登):
    """甲红守卫：败方草案作废后求升正，正式倒垛不得再增。"""
    fx = 双路同格倒垛双登
    client, auth = fx["client"], fx["auth"]

    assert client.post(f"/api/restacks/{fx['draft_a']['id']}/promote", headers=fx["ha"]).status_code == 200

    lose = client.post(f"/api/restacks/{fx['draft_b']['id']}/promote", headers=fx["hb"])
    assert lose.status_code == 400
    assert "作废" in lose.json()["detail"]

    rows = _restacks(client, auth, fx["bin_id"])
    assert sum(1 for r in rows if r["status"] == "正式") == 1
    assert {r["restack_code"]: r["status"] for r in rows}["RS-乙-002"] == "作废"

    # 败方不得再动垛吨：源垛仍 28，目标垛仍 12。
    assert float(_stack(client, auth, fx["from_stack_id"])["remain_tons"]) == 28.0
    assert float(_stack(client, auth, fx["to_stack_id"])["remain_tons"]) == 12.0

    dash = client.get("/api/dashboard", headers=auth).json()
    assert dash["restack"]["official_count"] == 1

    # 胜方重复升正同样禁止。
    again = client.post(f"/api/restacks/{fx['draft_a']['id']}/promote", headers=fx["ha"])
    assert again.status_code == 400
    assert "重复" in again.json()["detail"]
    dash = client.get("/api/dashboard", headers=auth).json()
    assert dash["restack"]["official_count"] == 1
