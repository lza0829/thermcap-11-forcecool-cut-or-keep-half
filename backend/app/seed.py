from __future__ import annotations
from app.db import db, init_schema
from app.services.common import now
from app.services.thermal import refresh_verify


def seed_if_empty() -> None:
    with db() as conn:
        init_schema(conn)
        n = conn.execute("SELECT COUNT(*) AS c FROM boards").fetchone()["c"]
        if n:
            return
        conn.execute("INSERT INTO boards(id, name, active) VALUES (1, '主芯', '是')")
        conn.execute("INSERT INTO boards(id, name, active) VALUES (2, '副芯', '否')")
        ts = now()
        conn.execute(
            "INSERT INTO probes(board_id, name, celsius, alive, at) VALUES (1, '壳温', 72.0, '是', ?)",
            (ts,),
        )
        conn.execute(
            "INSERT INTO probes(board_id, name, celsius, alive, at) VALUES (1, '结温', 74.5, '是', ?)",
            (ts,),
        )
        conn.execute(
            "INSERT INTO probes(board_id, name, celsius, alive, at) VALUES (2, '壳温', 41.0, '是', ?)",
            (ts,),
        )
        conn.execute("INSERT INTO tier_state(board_id, tier, at) VALUES (1, '降频', ?)", (ts,))
        conn.execute("INSERT INTO tier_state(board_id, tier, at) VALUES (2, '全速', ?)", (ts,))
        # 主芯余量刚好够一笔许写（写扣点=5），同拍急冷与许写才有得比。
        conn.execute("INSERT INTO budget(board_id, points_left, points_cap) VALUES (1, 5, 100)")
        conn.execute("INSERT INTO budget(board_id, points_left, points_cap) VALUES (2, 100, 100)")
        conn.execute(
            "INSERT INTO cool_state(board_id, remain_sec, forced, fan, epoch, pending, state) "
            "VALUES (1, 12, '否', '怠速', 0, '否', '无')"
        )
        conn.execute(
            "INSERT INTO cool_state(board_id, remain_sec, forced, fan, epoch, pending, state) "
            "VALUES (2, 0, '否', '怠速', 0, '否', '无')"
        )
        conn.execute(
            "INSERT INTO rules(id, up_celsius, down_celsius, cool_seconds, write_cost, frozen, listening) "
            "VALUES (1, 70.0, 45.0, 20, 5, '否', '打断')"
        )
        conn.execute(
            "INSERT INTO events(board_id, kind, detail, at) VALUES (1, '种子', '主芯降频待命', ?)",
            (ts,),
        )
        conn.execute(
            "INSERT INTO events(board_id, kind, detail, at) VALUES (1, '常冷11甲', '普通冷却滴答旁证|非急冷入口', ?)",
            (ts,),
        )
        # 落点初始为空：同拍急冷打断许写后，落点应为空（不得留下急冷子）。
        refresh_verify(conn, 1)
        refresh_verify(conn, 2)
