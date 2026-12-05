"""倒垛登记：两路草案先入匣并行，正式倒垛只在胜方升正时改写一次。

口径（乙案）：同仓格双路抢倒垛，两路司索各自登记草案（草案匣），互不影响正式栏；
升正时在「仓格倒垛互斥」临界段内同事务裁决——倒垛升正、仓格占用、垛吨搬移、
败方草案作废一并落库。败方草案仅留争用痕，不得升正，不得刷成已倒。
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException

from backend import bin_hold, mutex, stack_flow, store
from backend.policy import PolicyError, assert_stack_has_tons


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_restack(conn, restack_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM restack_orders WHERE id=?", (restack_id,))


def list_restacks(conn, bin_id: int | None = None) -> list[dict]:
    base = """
        SELECT r.*, b.bin_code,
               sf.stack_code AS from_stack_code, st.stack_code AS to_stack_code
        FROM restack_orders r
        JOIN yard_bins b ON b.id = r.bin_id
        JOIN stack_pallets sf ON sf.id = r.from_stack_id
        JOIN stack_pallets st ON st.id = r.to_stack_id
    """
    if bin_id is None:
        return store.fetchall(conn, base + " ORDER BY r.id DESC")
    return store.fetchall(conn, base + " WHERE r.bin_id=? ORDER BY r.id DESC", (bin_id,))


def _trace_lost(conn, actor: str, now: str) -> None:
    """争用痕：败方只在此留名，不进正式栏。"""
    conn.execute(
        "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
        (bin_hold.RESTACK_LOCK, actor, "lost", now),
    )


def _void_draft(conn, draft: dict, now: str, reason: str, *, trace: bool = True) -> None:
    """败方草案作废：幂等（只裁草案），留争用痕与日志。"""
    cur = conn.execute(
        "UPDATE restack_orders SET status='作废' WHERE id=? AND status='草案'",
        (draft["id"],),
    )
    if cur.rowcount:
        if trace:
            _trace_lost(conn, draft["operator"], now)
        store.write_journal(
            conn,
            draft["operator"],
            "restack.void",
            f"restack:{draft['id']}",
            {"reason": reason, "bin_id": draft["bin_id"], "restack_code": draft["restack_code"]},
        )


def open_restack(
    conn,
    *,
    restack_code: str,
    bin_id: int,
    from_stack_id: int,
    to_stack_id: int,
    tons: float,
    lane: str,
    actor: str,
) -> dict:
    """登记倒垛草案。草案匣并行：不动仓格占用，不动垛吨，不进正式栏。"""
    b = bin_hold.get_bin(conn, bin_id)
    if not b:
        raise LookupError("仓格不存在")
    if b["status"] != "空闲":
        raise PolicyError("仓格已占用，禁止再挂倒垛草案")
    src = stack_flow.get_stack(conn, from_stack_id)
    if not src:
        raise LookupError("源垛不存在")
    dst = stack_flow.get_stack(conn, to_stack_id)
    if not dst:
        raise LookupError("目标垛不存在")
    if from_stack_id == to_stack_id:
        raise PolicyError("源垛与目标垛不得相同")
    if float(tons) <= 0:
        raise PolicyError("倒垛吨须为正")
    lane = (lane or "甲").strip()
    if not lane:
        raise PolicyError("路别不得为空")

    now = _now()
    cur = conn.execute(
        """INSERT INTO restack_orders(
             restack_code, bin_id, from_stack_id, to_stack_id, tons, lane, status, operator, created_at
           ) VALUES (?,?,?,?,?,?,'草案',?,?)""",
        (restack_code, bin_id, from_stack_id, to_stack_id, tons, lane, actor, now),
    )
    rid = cur.lastrowid
    store.write_journal(
        conn,
        actor,
        "restack.draft",
        f"restack:{rid}",
        {"restack_code": restack_code, "bin_id": bin_id, "lane": lane, "tons": tons},
    )
    conn.commit()
    return get_restack(conn, rid)


def promote_restack(conn, restack_id: int, actor: str) -> dict:
    """升正：互斥临界段内同事务裁决，正式倒垛栏只改写一次。"""
    draft = get_restack(conn, restack_id)
    if not draft:
        raise LookupError("倒垛单不存在")
    if draft["status"] == "正式":
        raise PolicyError("倒垛单已升正，禁止重复登记")
    if draft["status"] == "作废":
        raise PolicyError("倒垛草案已作废，禁止升正")

    now = _now()
    b = bin_hold.get_bin(conn, draft["bin_id"])
    if b["status"] != "空闲":
        # 仓格已被胜方占用：败方作废，仅留争用痕，不碰互斥锁（不留 won 痕）。
        _void_draft(conn, draft, now, "仓格已占用")
        conn.commit()
        raise PolicyError("仓格已占用，倒垛草案作废")

    held = False
    try:
        mutex.acquire(conn, bin_hold.RESTACK_LOCK, actor)
        held = True
    except HTTPException:
        # 互斥落败：锁争用服务已写 lost 痕，草案作废即可，不重复留痕。
        _void_draft(conn, draft, now, "互斥落败", trace=False)
        conn.commit()
        raise
    try:
        # 持锁复核仓格：倒垛与仓格占用必须联改。
        b2 = bin_hold.get_bin(conn, draft["bin_id"])
        if b2["status"] != "空闲":
            _void_draft(conn, draft, now, "仓格已占用")
            conn.commit()
            raise PolicyError("仓格已占用，倒垛草案作废")
        src = stack_flow.get_stack(conn, draft["from_stack_id"])
        dst = stack_flow.get_stack(conn, draft["to_stack_id"])
        tons = float(draft["tons"])
        assert_stack_has_tons(src, tons)
        if float(dst["remain_tons"]) + tons > float(dst["cap_tons"]) + 1e-9:
            raise PolicyError("目标垛容量不足，无法升正")

        conn.execute(
            "UPDATE restack_orders SET status='正式', promoted_at=? WHERE id=? AND status='草案'",
            (now, restack_id),
        )
        # 同格败方草案一并作废，仅留争用痕。
        for sib in store.fetchall(
            conn,
            "SELECT * FROM restack_orders WHERE bin_id=? AND id<>? AND status='草案'",
            (draft["bin_id"], restack_id),
        ):
            _void_draft(conn, sib, now, "同格败方")
        bin_hold.occupy(conn, draft["bin_id"], restack_id, now)
        src_rem = float(src["remain_tons"]) - tons
        conn.execute(
            "UPDATE stack_pallets SET remain_tons=?, status=?, updated_at=? WHERE id=?",
            (max(0, src_rem), "在储" if src_rem > 0.01 else "空垛", now, src["id"]),
        )
        dst_rem = float(dst["remain_tons"]) + tons
        conn.execute(
            "UPDATE stack_pallets SET remain_tons=?, status=?, updated_at=? WHERE id=?",
            (dst_rem, "在储" if dst_rem < float(dst["cap_tons"]) * 0.95 else "满垛", now, dst["id"]),
        )
        store.write_journal(
            conn,
            actor,
            "restack.promote",
            f"restack:{restack_id}",
            {"restack_code": draft["restack_code"], "bin_id": draft["bin_id"], "tons": tons},
        )
        conn.commit()
    finally:
        if held:
            try:
                mutex.release(conn, bin_hold.RESTACK_LOCK, actor)
            except HTTPException:
                pass
    return get_restack(conn, restack_id)


def restack_board(conn) -> dict:
    """总览口径：正式倒垛只数升正行，草案/作废另列，不得混入。"""
    rows = store.fetchall(conn, "SELECT status, tons FROM restack_orders")
    official = [r for r in rows if r["status"] == "正式"]
    return {
        "official_count": len(official),
        "official_tons": round(sum(float(r["tons"]) for r in official), 2),
        "draft_count": sum(1 for r in rows if r["status"] == "草案"),
        "void_count": sum(1 for r in rows if r["status"] == "作废"),
    }
