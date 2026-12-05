"""仓格占用：倒垛胜方升正时与倒垛登记联改，草案期一律静默。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import store

#: 同仓格双路抢倒垛的互斥名（升正临界段全局唯一）。
RESTACK_LOCK = "仓格倒垛互斥"

_DEMO_BINS = (
    ("CG-东-01", "东场硬化区"),
    ("CG-东-02", "东场硬化区"),
    ("CG-西-01", "西场苫盖区"),
    ("CG-西-02", "西场苫盖区"),
)


def ensure_demo_bins(conn) -> None:
    """演示仓格：缺则补，幂等。"""
    now = datetime.now(timezone.utc).isoformat()
    for code, zone in _DEMO_BINS:
        if store.fetchone(conn, "SELECT id FROM yard_bins WHERE bin_code=?", (code,)):
            continue
        conn.execute(
            "INSERT INTO yard_bins(bin_code, zone_name, status, occupant_restack_id, updated_at)"
            " VALUES (?,?,'空闲',NULL,?)",
            (code, zone, now),
        )
    conn.commit()


def get_bin(conn, bin_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM yard_bins WHERE id=?", (bin_id,))


def list_bins(conn) -> list[dict]:
    """仓格占用看板： occupant 只联正式倒垛，草案/作废不得刷成已倒。"""
    return store.fetchall(
        conn,
        """
        SELECT b.*, r.restack_code AS occupant_code, r.lane AS occupant_lane,
               r.tons AS occupant_tons, r.operator AS occupant_operator,
               r.promoted_at AS occupant_promoted_at
        FROM yard_bins b
        LEFT JOIN restack_orders r
          ON r.id = b.occupant_restack_id AND r.status = '正式'
        ORDER BY b.bin_code
        """,
    )


def occupy(conn, bin_id: int, restack_id: int, now: str) -> None:
    """占用仓格。只在倒垛升正事务里调用，禁止单独落库。"""
    conn.execute(
        "UPDATE yard_bins SET status='占用', occupant_restack_id=?, updated_at=? WHERE id=?",
        (restack_id, now, bin_id),
    )


def bin_board(conn) -> dict:
    bins = list_bins(conn)
    return {
        "bin_count": len(bins),
        "occupied_count": sum(1 for b in bins if b["status"] == "占用"),
        "bins": bins,
    }
