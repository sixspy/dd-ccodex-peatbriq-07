"""race_pb_f07_bin · 同仓格双路抢倒垛登记争用演示（peatbriq-07）。

两路司索（rigger_a / rigger_b）同抢一仓格倒垛：双草案入匣后连升，
只许一路升正——败方作废留争用痕，仓格占用与正式倒垛不得双登。

用法：python3 scripts/race_pb_f07_bin.py
退出码：0 = 口径成立；1 = 见红（双升正 / 假已倒 / 互斥双成）。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="pb_f07_")
    import os

    os.environ["PEATBRIQ_DB"] = str(Path(tmp) / "race.db")

    from fastapi.testclient import TestClient

    import app as app_mod
    from backend import bin_hold, mutex

    app_mod._CONN = None
    client = TestClient(app_mod.app)

    def login(name):
        r = client.post("/api/login", json={"login_name": name, "password": "peat-demo"})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    auth = login("briquer")
    ha = login("rigger_a")
    hb = login("rigger_b")

    # 备料：主链路挣正式热值证，源垛入 40 吨。
    client.patch("/api/stubs/moisture", headers=auth, json={"linked": True, "last_pct": 24.5})
    client.patch("/api/stubs/calorimeter", headers=auth, json={"linked": True, "last_mj_kg": 19.2})
    led = client.post("/api/ledgers", headers=auth, json={
        "ledger_code": "CL-RACE", "pit_id": 2, "wet_tons": 12.0, "fibre_grade": "藓丘"}).json()
    rack = client.post("/api/racks", headers=auth, json={
        "rack_code": "DR-RACE", "drying_mode": "棚内翻晒", "ledger_ids": [led["id"]], "note": ""}).json()
    client.post("/api/dry-readings", headers=auth, json={"rack_id": rack["id"], "use_stub": True})
    client.post(f"/api/racks/{rack['id']}/close", headers=auth)
    shift = client.post("/api/shifts", headers=auth, json={
        "shift_code": "SH-RACE", "machine_id": 1, "rack_ids": [rack["id"]], "brick_plan": 400, "note": ""}).json()
    client.patch(f"/api/shifts/{shift['id']}/bricks", headers=auth, json={"brick_count": 420})
    client.post("/api/cal-samples", headers=auth, json={"shift_id": shift["id"], "moisture_pct": 22.0, "use_stub": True})
    client.post(f"/api/shifts/{shift['id']}/batch", headers=auth)
    cert = client.post("/api/certs", headers=auth, json={
        "cert_code": "CF-RACE", "shift_id": shift["id"], "as_shadow": False}).json()
    dst = client.post("/api/stacks", headers=auth, json={
        "stack_code": "ST-竞用目标", "yard_slot": "四号封存", "cap_tons": 400}).json()
    client.post("/api/intakes", headers=auth, json={
        "intake_code": "IN-RACE", "stack_id": 1, "cert_id": cert["id"], "tons_in": 40.0, "as_shadow": False})

    bin_id = next(b for b in client.get("/api/bins", headers=auth).json() if b["status"] == "空闲")["id"]
    print(f"[布格] 仓格 bin_id={bin_id} 源垛=1(40t) 目标垛={dst['id']}(0t)")

    # 双路同格双登：甲乙各挂 12 吨草案。
    drafts = {}
    for h, code, lane in ((ha, "RS-甲-101", "甲"), (hb, "RS-乙-102", "乙")):
        r = client.post("/api/restacks", headers=h, json={
            "restack_code": code, "bin_id": bin_id, "from_stack_id": 1,
            "to_stack_id": dst["id"], "tons": 12.0, "lane": lane})
        assert r.status_code == 200, r.text
        drafts[lane] = r.json()
        print(f"[双登] {code} 路{lane} 草案入匣 status={r.json()['status']}")

    # 连升：甲先乙后，乙须败。
    win = client.post(f"/api/restacks/{drafts['甲']['id']}/promote", headers=ha)
    lose = client.post(f"/api/restacks/{drafts['乙']['id']}/promote", headers=hb)
    print(f"[裁决] 甲路升正 → {win.status_code}；乙路升正 → {lose.status_code} {lose.json().get('detail', '')}")

    rows = client.get("/api/restacks", headers=auth, params={"bin_id": bin_id}).json()
    for r in rows:
        print(f"[落库] {r['restack_code']} 路{r['lane']} → {r['status']}")
    b = next(x for x in client.get("/api/bins", headers=auth).json() if x["id"] == bin_id)
    print(f"[仓格] {b['bin_code']} {b['status']} 已倒={b['occupant_code']} 路={b['occupant_lane']} 吨={b['occupant_tons']}")
    dash = client.get("/api/dashboard", headers=auth).json()["restack"]
    print(f"[总览] 正式倒垛 {dash['official_count']} 单 / {dash['official_tons']} 吨 · 作废 {dash['void_count']}")
    traces = [t for t in client.get("/api/mutex", headers=auth).json()["traces"]
              if t["lock_name"] == bin_hold.RESTACK_LOCK]
    for t in traces:
        print(f"[争用痕] {t['actor']} {t['outcome']}")

    stacks = {s["id"]: s for s in client.get("/api/stacks", headers=auth).json()}
    checks = [
        ("胜方升正 200", win.status_code == 200),
        ("败方升正 400", lose.status_code == 400),
        ("正式倒垛唯一", dash["official_count"] == 1),
        ("总览不双登", dash["official_tons"] == 12.0),
        ("败方作废", {r["restack_code"]: r["status"] for r in rows}["RS-乙-102"] == "作废"),
        ("仓格挂胜方", b["occupant_code"] == "RS-甲-101"),
        ("源垛只减一份", float(stacks[1]["remain_tons"]) == 28.0),
        ("目标垛只增一份", float(stacks[dst["id"]]["remain_tons"]) == 12.0),
        ("争用痕一 won", [t["outcome"] for t in traces if t["actor"] == "rigger_a"] == ["won"]),
        ("争用痕一 lost", [t["outcome"] for t in traces if t["actor"] == "rigger_b"] == ["lost"]),
        ("锁终须空", not [h for h in mutex.list_state(app_mod.db())["holders"]
                    if h["lock_name"] == bin_hold.RESTACK_LOCK]),
    ]
    bad = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print("---")
    if bad:
        print(f"见红：{'、'.join(bad)}")
        return 1
    print("口径成立：同仓格双路抢倒垛，只许一路升正。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
