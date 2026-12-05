"""peatbriq-07 幻象守卫：垛场页不得把败方刷成已倒。

乙红：垛场页把败方刷成已倒。草案期仓格须静，升正后只刷胜方。
页巡：倒垛页、垛场页、总览页、发运页、登录页。
"""
from __future__ import annotations

import json


def test_草案期仓格不刷已倒(双路同格倒垛双登):
    """双草案在匣，仓格看板不得提前亮已倒。"""
    fx = 双路同格倒垛双登
    client, auth = fx["client"], fx["auth"]

    bins = client.get("/api/bins", headers=auth).json()
    b = next(x for x in bins if x["id"] == fx["bin_id"])
    assert b["status"] == "空闲"
    assert b["occupant_code"] is None
    assert b["occupant_lane"] is None
    # 两路草案单号都不得漏进仓格占用口径。
    assert "RS-甲-001" not in json.dumps(b, ensure_ascii=False)
    assert "RS-乙-002" not in json.dumps(b, ensure_ascii=False)


def test_垛场页只刷胜方已倒(双路同格倒垛双登):
    """升正后：仓格只挂胜方单号，败方单号不得出现在占用口径。"""
    fx = 双路同格倒垛双登
    client, auth = fx["client"], fx["auth"]

    assert client.post(f"/api/restacks/{fx['draft_a']['id']}/promote", headers=fx["ha"]).status_code == 200

    bins = client.get("/api/bins", headers=auth).json()
    b = next(x for x in bins if x["id"] == fx["bin_id"])
    assert b["status"] == "占用"
    assert b["occupant_code"] == "RS-甲-001"
    assert b["occupant_lane"] == "甲"
    assert float(b["occupant_tons"]) == fx["tons"]
    assert b["occupant_promoted_at"]
    # 败方不得在仓格看板留形。
    assert "RS-乙-002" not in json.dumps(b, ensure_ascii=False)
    assert "乙" != (b["occupant_lane"] or "")

    # 全仓格看板：已倒仓格恰此一格。
    occupied = [x for x in bins if x["status"] == "占用"]
    assert len(occupied) == 1
    assert occupied[0]["occupant_code"] == "RS-甲-001"

    # 倒垛登记口径：败方作废，不是已倒。
    rows = client.get("/api/restacks", headers=auth, params={"bin_id": fx["bin_id"]}).json()
    by_code = {r["restack_code"]: r["status"] for r in rows}
    assert by_code["RS-乙-002"] == "作废"
    assert by_code["RS-甲-001"] == "正式"


def test_页巡五页(client, auth):
    """页巡：倒垛页、垛场页、总览页、发运页、登录页皆可达且有页标记。"""
    pages = {
        "/restack.html": 'data-page="restack"',  # 倒垛页
        "/stack.html": 'data-page="stack"',  # 垛场页
        "/index.html": 'data-page="home"',  # 总览页
        "/ship.html": 'data-page="ship"',  # 发运页
        "/login.html": 'data-page="login"',  # 登录页
    }
    for path, marker in pages.items():
        r = client.get(path)
        assert r.status_code == 200, path
        assert marker in r.text, path

    # 倒垛页标题与导航登记在案。
    assert "倒垛登记" in client.get("/restack.html").text
    shell = client.get("/assets/vue-shell.js").text
    assert "/restack.html" in shell and "倒垛登记" in shell
    appjs = client.get("/assets/app.js").text
    assert "renderRestack" in appjs

    # 登录页可登录，总览接口带倒垛口径。
    r = client.post("/api/login", json={"login_name": "rigger_a", "password": "peat-demo"})
    assert r.status_code == 200
    dash = client.get("/api/dashboard", headers=auth).json()
    assert "restack" in dash
    assert set(dash["restack"]) >= {"official_count", "official_tons", "draft_count", "void_count"}
