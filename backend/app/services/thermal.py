from __future__ import annotations
import json
import sqlite3
from app.services.common import (
    TIERS, now, FORCE_CHILD,
    LISTEN_INTERRUPT, LISTEN_WRITE_FIRST, LISTENS,
)

# 口径：同拍急冷与许写，一次只听一种，由温规 listening 选定。
# 听打断：急冷一旦开始（半截）就先把同拍那笔许写回退，成功保持回退并把温度/
#   风扇/急冷标记打下去；失败则温度与标记也回拍到拍前。
# 听先完成：许写按按下时档位与余量口径成功落点扣点；急冷只改探温/风扇/急冷
#   标记，不撤已成功落点、不暗补已扣预算；半截失败只回温度与标记，不动落点预算。
# 两种听法都读同一份库内真源，投影/回执/烫迹跟出所听结论。

SAMPLE_KEY = "样本"


def active_board_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM boards WHERE active='是' LIMIT 1").fetchone()
    if not row:
        raise RuntimeError("无活动板芯")
    return int(row["id"])


def get_tier(conn: sqlite3.Connection, board_id: int) -> str:
    row = conn.execute("SELECT tier FROM tier_state WHERE board_id=?", (board_id,)).fetchone()
    return row["tier"] if row else "全速"


def get_budget(conn: sqlite3.Connection, board_id: int) -> tuple[int, int]:
    row = conn.execute("SELECT points_left, points_cap FROM budget WHERE board_id=?", (board_id,)).fetchone()
    return (int(row["points_left"]), int(row["points_cap"])) if row else (0, 0)


def get_rules(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT * FROM rules WHERE id=1").fetchone()


def get_listening(conn: sqlite3.Connection) -> str:
    rules = get_rules(conn)
    if rules is not None and "listening" in rules.keys():
        v = rules["listening"]
        if v in LISTENS:
            return v
    return LISTEN_INTERRUPT


def get_cool(conn: sqlite3.Connection, board_id: int) -> sqlite3.Row:
    return conn.execute("SELECT * FROM cool_state WHERE board_id=?", (board_id,)).fetchone()


def max_probe_c(conn: sqlite3.Connection, board_id: int) -> float:
    row = conn.execute(
        "SELECT MAX(celsius) AS c FROM probes WHERE board_id=? AND alive='是'",
        (board_id,),
    ).fetchone()
    return float(row["c"] or 0.0)


def add_event(conn: sqlite3.Connection, board_id: int, kind: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO events(board_id, kind, detail, at) VALUES (?,?,?,?)",
        (board_id, kind, detail, now()),
    )


def set_tier(conn: sqlite3.Connection, board_id: int, tier: str, detail: str) -> None:
    if tier not in TIERS:
        raise ValueError("未知档位")
    conn.execute(
        "INSERT INTO tier_state(board_id, tier, at) VALUES (?,?,?) "
        "ON CONFLICT(board_id) DO UPDATE SET tier=excluded.tier, at=excluded.at",
        (board_id, tier, now()),
    )
    add_event(conn, board_id, "改档", f"{tier}|{detail}")


def landing_value(conn: sqlite3.Connection, board_id: int) -> str | None:
    row = conn.execute(
        "SELECT value FROM store_kv WHERE board_id=? AND key=?", (board_id, SAMPLE_KEY)
    ).fetchone()
    return row["value"] if row else None


def set_landing(conn: sqlite3.Connection, board_id: int, value: str | None) -> None:
    if value is None:
        conn.execute("DELETE FROM store_kv WHERE board_id=? AND key=?", (board_id, SAMPLE_KEY))
        return
    conn.execute(
        "INSERT INTO store_kv(board_id, key, value) VALUES (?,?,?) "
        "ON CONFLICT(board_id, key) DO UPDATE SET value=excluded.value",
        (board_id, SAMPLE_KEY, value),
    )


def last_write(conn: sqlite3.Connection, board_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM write_log WHERE board_id=? ORDER BY id DESC LIMIT 1", (board_id,)
    ).fetchone()


def rollback_write(conn: sqlite3.Connection, board_id: int, row: sqlite3.Row,
                   new_result: str, note: str) -> dict:
    """把一笔已落点的许写整体回退：预算回写前、落点回写前、回执改失败。

    只有库内现值仍是这笔写留下的值时才回退，避免把后来的操作一并吃掉。
    """
    payload = row["payload"]
    budget_before = row["budget_before"]
    budget_after = row["budget_after"]
    landing_before = row["landing_before"]
    left, _cap = get_budget(conn, board_id)
    cur_landing = landing_value(conn, board_id)

    budget_back = False
    if budget_before is not None and budget_after is not None and left == int(budget_after):
        conn.execute(
            "UPDATE budget SET points_left=? WHERE board_id=?", (int(budget_before), board_id)
        )
        left = int(budget_before)
        budget_back = True

    landing_back = False
    if cur_landing == payload:
        if landing_before in (None, "", FORCE_CHILD):
            restore = None
        else:
            restore = landing_before
        set_landing(conn, board_id, restore)
        landing_back = True

    conn.execute(
        "UPDATE write_log SET result=?, interrupted='是', note=?, budget_after=? WHERE id=?",
        (new_result, note, left, row["id"]),
    )
    return {
        "payload": payload,
        "budget_before": budget_before,
        "budget_after": budget_after,
        "budget_back": budget_back,
        "landing_before": landing_before,
        "landing_back": landing_back,
        "left": left,
    }


def _snapshot_temps(conn: sqlite3.Connection, board_id: int) -> str:
    rows = conn.execute(
        "SELECT id, celsius FROM probes WHERE board_id=? AND alive='是'", (board_id,)
    ).fetchall()
    return json.dumps({str(r["id"]): float(r["celsius"]) for r in rows}, ensure_ascii=False)


def _restore_temps(conn: sqlite3.Connection, board_id: int, blob: str) -> None:
    try:
        temps = json.loads(blob or "{}")
    except ValueError:
        temps = {}
    ts = now()
    for pid, celsius in temps.items():
        conn.execute(
            "UPDATE probes SET celsius=?, at=? WHERE id=? AND board_id=?",
            (float(celsius), ts, int(pid), board_id),
        )


def begin_force_cool(conn: sqlite3.Connection, board_id: int) -> dict:
    """半截急冷：开拍、记账。听打断时同拍那笔许写先回退；听先完成时不动许写。"""
    cool = get_cool(conn, board_id)
    if cool is None:
        return {"状态": "无冷却态"}
    if cool["pending"] == "是":
        return {"状态": "进行中", "重复": True, "epoch": int(cool["epoch"])}

    listen = get_listening(conn)
    pair_id = cool["pending_write_id"]
    pair = None
    if pair_id is not None:
        pair = conn.execute("SELECT * FROM write_log WHERE id=?", (int(pair_id),)).fetchone()
        if pair is not None and (pair["interrupted"] == "是" or not str(pair["result"]).startswith("成功")):
            pair = None

    epoch = int(cool["epoch"]) + 1
    max_before = max_probe_c(conn, board_id)
    # 写前余量拓印：同拍有许写时取那笔写的写前值，否则取开拍时现值。
    pre_left = int(pair["budget_before"]) if pair is not None and pair["budget_before"] is not None \
        else get_budget(conn, board_id)[0]
    conn.execute(
        "INSERT INTO cool_undo(board_id, epoch, prev_forced, prev_fan, prev_remain, prev_state, "
        "prev_pending_write_id, temps, max_before, write_id, at) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(board_id) DO UPDATE SET epoch=excluded.epoch, prev_forced=excluded.prev_forced, "
        "prev_fan=excluded.prev_fan, prev_remain=excluded.prev_remain, prev_state=excluded.prev_state, "
        "prev_pending_write_id=excluded.prev_pending_write_id, temps=excluded.temps, "
        "max_before=excluded.max_before, write_id=excluded.write_id, at=excluded.at",
        (
            board_id, epoch, cool["forced"], cool["fan"], int(cool["remain_sec"]), cool["state"],
            pair["id"] if pair is not None else None,
            _snapshot_temps(conn, board_id), max_before,
            pair["id"] if pair is not None else None, now(),
        ),
    )
    conn.execute(
        "UPDATE cool_state SET pending='是', state='进行中', epoch=?, max_before=?, max_after=NULL, "
        "pending_write_id=?, pre_left=?, listen=?, at=? WHERE board_id=?",
        (epoch, max_before, pair["id"] if pair is not None else None, pre_left, listen, now(), board_id),
    )

    # 听打断：开拍即回退同拍许写；听先完成：保留已成功落点与扣点。
    if pair is not None and listen == LISTEN_INTERRUPT:
        info = rollback_write(
            conn, board_id, pair, "失败:急冷打断回退",
            "原回执:成功|急冷半截先回退",
        )
        conn.execute("UPDATE write_log SET note=? WHERE id=?", (info_note(info), pair["id"]))
        conn.execute("UPDATE cool_state SET pending_write_id=NULL WHERE board_id=?", (board_id,))
        detail = (
            f"急冷打断许写|已回退|载荷={info['payload']}|余量{info['budget_after']}→{info['left']}"
            f"|落点={info['landing_before'] or '空'}"
        )
        add_event(conn, board_id, "急冷打断", detail)
    elif pair is not None and listen == LISTEN_WRITE_FIRST:
        add_event(
            conn, board_id, "急冷开拍",
            f"听先完成|保留落点={landing_value(conn, board_id) or '空'}|已扣预算不补",
        )
        info = {
            "payload": pair["payload"],
            "budget_before": pair["budget_before"],
            "budget_after": pair["budget_after"],
            "budget_back": False,
            "landing_before": pair["landing_before"],
            "landing_back": False,
            "left": get_budget(conn, board_id)[0],
            "kept": True,
        }
    else:
        info = None
        add_event(conn, board_id, "急冷开始", f"半截|epoch={epoch}|无同拍许写")

    return {"状态": "进行中", "epoch": epoch, "打断": info, "听法": listen}


def info_note(info: dict) -> str:
    return (
        f"原回执:成功|急冷打断回退|写前余量={info['budget_before']}"
        f"|落点回退={info['landing_before'] or '空'}"
    )


def confirm_force_cool(conn: sqlite3.Connection, board_id: int, success: bool = True) -> dict:
    cool = get_cool(conn, board_id)
    if cool is None:
        return {"状态": "无冷却态"}
    undo = conn.execute("SELECT * FROM cool_undo WHERE board_id=?", (board_id,)).fetchone()
    listen = get_listening(conn)

    if success:
        if cool["pending"] != "是" or undo is None:
            # 未开拍就直接成功：补一次半截开拍，保证同拍许写也按当前听法处理
            begin_force_cool(conn, board_id)
            cool = get_cool(conn, board_id)
            undo = conn.execute("SELECT * FROM cool_undo WHERE board_id=?", (board_id,)).fetchone()
        conn.execute(
            "UPDATE probes SET celsius = MAX(20.0, celsius - 20.0), at=? WHERE board_id=? AND alive='是'",
            (now(), board_id),
        )
        max_after = max_probe_c(conn, board_id)
        max_before = float(undo["max_before"]) if undo is not None else max_after
        conn.execute(
            "UPDATE cool_state SET remain_sec=0, forced='是', fan='强风', state='成功', pending='否', "
            "pending_write_id=-1, max_after=?, listen=?, at=? WHERE board_id=?",
            (max_after, listen, now(), board_id),
        )
        # 红线守卫只对听打断成立：急冷成功后落点不得停在急冷子。
        # 听先完成时，急冷子可以是已成功许写的落点，不得清掉。
        if listen == LISTEN_INTERRUPT and landing_value(conn, board_id) == FORCE_CHILD:
            set_landing(conn, board_id, None)
            add_event(conn, board_id, "急冷清理", "落点=急冷子|清空")

        tier_before = get_tier(conn, board_id)
        maybe_auto_tier(conn, board_id, tag="急冷连带")
        tier_after = get_tier(conn, board_id)
        if tier_after != tier_before:
            add_event(conn, board_id, "急冷连带", f"档位{tier_before}→{tier_after}|降温连带现象")

        # 听打断：同拍许写在开拍时已回退；若库内还记着未回退的配对写，这里再兜一次。
        info = None
        if listen == LISTEN_INTERRUPT and undo is not None and undo["write_id"] is not None:
            row = conn.execute("SELECT * FROM write_log WHERE id=?", (int(undo["write_id"]),)).fetchone()
            if row is not None and row["interrupted"] != "是" and str(row["result"]).startswith("成功"):
                info = rollback_write(conn, board_id, row, "失败:急冷打断回退", info_note({}))

        landing = landing_value(conn, board_id)
        add_event(
            conn, board_id, "急冷",
            f"强风|成功|最高{max_before:.1f}→{max_after:.1f}|落点={landing or '空'}|急冷标记=是|听法={listen}",
        )
        conn.execute("DELETE FROM cool_undo WHERE board_id=?", (board_id,))
        return {
            "状态": "成功",
            "急冷标记": "是",
            "最高前": max_before,
            "最高后": max_after,
            "最高": max_after,
            "落点": landing,
            "打断": info,
            "听法": listen,
            "档位": get_tier(conn, board_id),
        }

    # 半截失败：温度与标记回拍前。
    # 听打断：落点与余量已在开拍时回退；听先完成：已成功落点与扣点不动，只回温度标记。
    if undo is not None:
        _restore_temps(conn, board_id, undo["temps"])
        conn.execute(
            "UPDATE cool_state SET remain_sec=?, forced=?, fan=?, state='失败', pending='否', "
            "pending_write_id=NULL, max_before=?, max_after=NULL, listen=?, at=? WHERE board_id=?",
            (
                int(undo["prev_remain"]), undo["prev_forced"], undo["prev_fan"],
                float(undo["max_before"]), listen, now(), board_id,
            ),
        )
        if listen == LISTEN_INTERRUPT and undo["write_id"] is not None:
            row = conn.execute("SELECT * FROM write_log WHERE id=?", (int(undo["write_id"]),)).fetchone()
            if row is not None:
                conn.execute(
                    "UPDATE write_log SET result='失败:急冷未成回退', interrupted='是', note=? WHERE id=?",
                    ("原回执:成功|急冷未确认完成|整拍回退", row["id"]),
                )
        conn.execute("DELETE FROM cool_undo WHERE board_id=?", (board_id,))
    else:
        conn.execute(
            "UPDATE cool_state SET state='失败', pending='否', pending_write_id=NULL, listen=?, at=? WHERE board_id=?",
            (listen, now(), board_id),
        )
    note = "半截未成|温度标记与落点同回拍前" if listen == LISTEN_INTERRUPT \
        else "半截未成|温度标记回拍前|已成功落点与扣点不撤"
    add_event(conn, board_id, "急冷失败", note)
    return {
        "状态": "失败",
        "急冷标记": get_cool(conn, board_id)["forced"],
        "最高": max_probe_c(conn, board_id),
        "落点": landing_value(conn, board_id),
        "听法": listen,
    }


def refresh_verify(conn: sqlite3.Connection, board_id: int) -> None:
    tier = get_tier(conn, board_id)
    left, cap = get_budget(conn, board_id)
    c = max_probe_c(conn, board_id)
    cool = get_cool(conn, board_id)
    landing = landing_value(conn, board_id)
    lw = last_write(conn, board_id)
    interrupted = lw["interrupted"] if lw is not None else "否"
    last_result = lw["result"] if lw is not None else "无"
    listen = get_listening(conn)
    proj = (
        f"档位={tier};探温最高={c:.1f};预算={left}/{cap};"
        f"冷却秒={cool['remain_sec'] if cool else 0};急冷={cool['forced'] if cool else '否'};"
        f"急冷态={cool['state'] if cool else '无'};落点={landing or '空'};"
        f"打断={interrupted};最近许写={last_result};听法={listen}"
    )
    conn.execute("DELETE FROM verify_proj WHERE board_id=?", (board_id,))
    conn.execute(
        "INSERT INTO verify_proj(board_id, kind, projection, at) VALUES (?,?,?,?)",
        (board_id, "综合", proj, now()),
    )


def maybe_auto_tier(conn: sqlite3.Connection, board_id: int, tag: str | None = None) -> None:
    rules = get_rules(conn)
    if rules and rules["frozen"] == "是":
        return
    c = max_probe_c(conn, board_id)
    cur = get_tier(conn, board_id)
    up = float(rules["up_celsius"])
    down = float(rules["down_celsius"])
    detail_tag = f"|{tag}" if tag else ""
    # simple ladder by temperature
    if c >= up + 15 and cur != "停写":
        set_tier(conn, board_id, "停写", f"高温{c:.1f}{detail_tag}")
    elif c >= up + 5 and cur in ("全速", "降频"):
        set_tier(conn, board_id, "只读", f"高温{c:.1f}{detail_tag}")
    elif c >= up and cur == "全速":
        set_tier(conn, board_id, "降频", f"过阈{c:.1f}{detail_tag}")
    elif c <= down and cur != "全速":
        cool = conn.execute("SELECT remain_sec FROM cool_state WHERE board_id=?", (board_id,)).fetchone()
        if cool and int(cool["remain_sec"]) <= 0:
            set_tier(conn, board_id, "全速", f"冷却后{c:.1f}{detail_tag}")
