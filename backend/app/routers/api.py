from __future__ import annotations
import sqlite3
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now, row_dict, LISTEN_TEXT
from app.services import thermal as th

router = APIRouter()


def _listen_text(conn: sqlite3.Connection) -> str:
    return LISTEN_TEXT.get(th.get_listening(conn), "听急冷打断许写")


class WriteIn(BaseModel):
    payload: str = Field(min_length=1, max_length=64)


class LoadIn(BaseModel):
    delta_c: float = 8.0


class CoolTickIn(BaseModel):
    seconds: int = 5


class RulesIn(BaseModel):
    up_celsius: float | None = None
    down_celsius: float | None = None
    cool_seconds: int | None = None
    write_cost: int | None = None
    frozen: str | None = None
    listening: str | None = None


class TierIn(BaseModel):
    tier: str


class BoardIn(BaseModel):
    board_id: int


class InflightIn(BaseModel):
    payload: str = Field(min_length=1, max_length=64)


class InflightFinishIn(BaseModel):
    id: int
    success: bool = True


class ForceIn(BaseModel):
    mode: str | None = None  # 空=一次执行到底；半截 / 失败 / 确认


def _log_write(conn: sqlite3.Connection, bid: int, payload: str, result: str,
               tier: str, budget_before: int, budget_after: int,
               landing_before: str | None, interrupted: str, note: str) -> int:
    cur = conn.execute(
        "INSERT INTO write_log(board_id, payload, result, tier_seen, budget_after, at, "
        "budget_before, landing_before, interrupted, note) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (bid, payload, result, tier, budget_after, now(), budget_before,
         landing_before or "", interrupted, note),
    )
    return int(cur.lastrowid)


def _clear_pair_candidate(conn: sqlite3.Connection, bid: int) -> None:
    """拍边界：清掉同拍配对与「急冷先成」守卫，下一拍重新配。"""
    conn.execute(
        "UPDATE cool_state SET pending_write_id=NULL WHERE board_id=? AND pending_write_id IS NOT NULL",
        (bid,),
    )


def apply_write(conn: sqlite3.Connection, bid: int, payload: str,
                success_result: str, fail_prefix: str, source: str) -> dict:
    """许写/半烫收口共用：按当前听法单点判定落点与扣点。

    听打断：急冷半截/先成时，本笔许写失败，不动落点与预算。
    听先完成：许写按拍前档位与余量口径成功落点扣点；急冷不撤已成功落点、
    不暗补已扣预算；仅档位/预算本身不足时才失败。
    """
    tier = th.get_tier(conn, bid)
    left, _cap = th.get_budget(conn, bid)
    rules = th.get_rules(conn)
    cost = int(rules["write_cost"]) if rules else 5
    cool = th.get_cool(conn, bid)
    landing_before = th.landing_value(conn, bid)
    listen = th.get_listening(conn)

    if listen == th.LISTEN_INTERRUPT:
        # 急冷半截（未确认完成）：本笔许写必须失败/回退，不动落点与预算。
        if cool is not None and cool["pending"] == "是":
            result = "失败:急冷打断回退"
            _log_write(conn, bid, payload, result, tier, left, left, landing_before, "是",
                       f"原回执:{success_result}|急冷半截未确认完成|落点与余量不动")
            th.add_event(conn, bid, source, f"{result}|{payload}|余量{left}不动|落点{landing_before or '空'}")
            th.add_event(conn, bid, "急冷打断", f"急冷半截未确认完成|拒{source}载荷={payload}|落点与余量不动")
            _clear_pair_candidate(conn, bid)
            th.refresh_verify(conn, bid)
            return {"结果": result, "档位": tier, "预算余": left, "落点": landing_before,
                    "打断": "是", "听法": _listen_text(conn)}

        if cool is not None and cool["pending_write_id"] is not None and int(cool["pending_write_id"]) < 0:
            # 急冷已成功并留下「本拍尚未处置许写」守卫，补按的许写一律打断。
            result = "失败:急冷打断回退"
            _log_write(conn, bid, payload, result, tier, left, left, landing_before, "是",
                       f"原回执:{success_result}|急冷先成|拒改落点")
            th.add_event(conn, bid, source, f"{result}|{payload}|余量{left}不动|落点{landing_before or '空'}")
            th.add_event(conn, bid, "急冷打断", f"急冷先成|拒{source}载荷={payload}|落点与余量不动")
            # 补按一次即消耗守卫；下一拍不再被上一拍的急冷余威拦住。
            conn.execute(
                "UPDATE cool_state SET pending_write_id=NULL WHERE board_id=? AND pending_write_id<0", (bid,)
            )
            th.refresh_verify(conn, bid)
            return {"结果": result, "档位": tier, "预算余": left, "落点": landing_before,
                    "打断": "是", "听法": _listen_text(conn)}

    result = success_result
    if tier == "停写":
        result = f"{fail_prefix}:停写档"
    elif tier == "只读":
        result = f"{fail_prefix}:只读档"
    elif left < cost:
        result = f"{fail_prefix}:预算不足"

    if not result.startswith("失败"):
        left2 = left - cost
        conn.execute("UPDATE budget SET points_left=? WHERE board_id=?", (left2, bid))
        th.set_landing(conn, bid, payload)
        left_after = left2
        interrupted = "否"
        note = ""
    else:
        left_after = left
        interrupted = "否"
        note = ""

    wid = _log_write(conn, bid, payload, result, tier, left, left_after,
                     landing_before, interrupted, note)
    th.add_event(conn, bid, source, f"{result}|{payload}")
    if result.startswith("失败"):
        _clear_pair_candidate(conn, bid)
    elif listen == th.LISTEN_INTERRUPT:
        # 只有听打断才把成功许写登记为急冷的配对回退对象；
        # 听先完成时急冷不撤已成功落点。
        conn.execute(
            "UPDATE cool_state SET pending_write_id=? WHERE board_id=?", (wid, bid)
        )
    th.refresh_verify(conn, bid)
    return {"结果": result, "档位": tier, "预算余": left_after,
            "落点": th.landing_value(conn, bid), "打断": interrupted,
            "听法": _listen_text(conn), "回执号": wid}


@router.get("/探温")
def list_probes():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM probes WHERE board_id=? ORDER BY id", (bid,)
        ).fetchall()
        return {"板芯": bid, "探头": [row_dict(r) for r in rows], "最高": th.max_probe_c(conn, bid)}


@router.get("/档位")
def get_tier():
    with db() as conn:
        bid = th.active_board_id(conn)
        return {"板芯": bid, "档位": th.get_tier(conn, bid), "听法": _listen_text(conn)}


@router.post("/档位/手动")
def set_tier_manual(body: TierIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        rules = th.get_rules(conn)
        if rules and rules["frozen"] == "是":
            raise HTTPException(400, "温规已冻结，拒手动改档")
        th.set_tier(conn, bid, body.tier, "手动")
        _clear_pair_candidate(conn, bid)
        th.refresh_verify(conn, bid)
        return {"板芯": bid, "档位": body.tier}


@router.get("/许写")
def list_writes():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM write_log WHERE board_id=? ORDER BY id DESC LIMIT 30", (bid,)
        ).fetchall()
        kv = conn.execute(
            "SELECT key, value FROM store_kv WHERE board_id=?", (bid,)
        ).fetchall()
        landing = th.landing_value(conn, bid)
        return {
            "板芯": bid,
            "回执": [row_dict(r) for r in rows],
            "落点": [row_dict(r) for r in kv],
            "落点有无": "有" if landing is not None else "无",
            "听法": _listen_text(conn),
        }


@router.post("/许写")
def do_write(body: WriteIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        return apply_write(conn, bid, body.payload, "成功", "失败", "许写")


@router.get("/负载")
def list_load():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM load_log WHERE board_id=? ORDER BY id DESC LIMIT 30", (bid,)
        ).fetchall()
        return {"板芯": bid, "记录": [row_dict(r) for r in rows]}


@router.post("/负载/加压")
def load_up(body: LoadIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        delta = float(body.delta_c)
        conn.execute(
            "UPDATE probes SET celsius = celsius + ?, at=? WHERE board_id=? AND alive='是'",
            (delta, now(), bid),
        )
        conn.execute(
            "INSERT INTO load_log(board_id, action, delta_c, result, at) VALUES (?,?,?,?,?)",
            (bid, "加压", delta, "成功", now()),
        )
        th.add_event(conn, bid, "加压", f"+{delta}")
        th.maybe_auto_tier(conn, bid)
        # start cool clock if heated
        cool_sec = int(th.get_rules(conn)["cool_seconds"])
        conn.execute(
            "UPDATE cool_state SET remain_sec=? WHERE board_id=?", (cool_sec, bid)
        )
        _clear_pair_candidate(conn, bid)
        th.refresh_verify(conn, bid)
        return {"最高": th.max_probe_c(conn, bid), "档位": th.get_tier(conn, bid)}


@router.post("/负载/卸压")
def load_down(body: LoadIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        delta = abs(float(body.delta_c))
        conn.execute(
            "UPDATE probes SET celsius = MAX(20.0, celsius - ?), at=? WHERE board_id=? AND alive='是'",
            (delta, now(), bid),
        )
        conn.execute(
            "INSERT INTO load_log(board_id, action, delta_c, result, at) VALUES (?,?,?,?,?)",
            (bid, "卸压", -delta, "成功", now()),
        )
        th.add_event(conn, bid, "卸压", f"-{delta}")
        th.maybe_auto_tier(conn, bid)
        _clear_pair_candidate(conn, bid)
        th.refresh_verify(conn, bid)
        return {"最高": th.max_probe_c(conn, bid), "档位": th.get_tier(conn, bid)}


@router.get("/冷却")
def get_cool():
    with db() as conn:
        bid = th.active_board_id(conn)
        row = th.get_cool(conn, bid)
        return {"板芯": bid, "冷却": row_dict(row), "听法": _listen_text(conn)}


@router.post("/冷却/滴答")
def cool_tick(body: CoolTickIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        row = th.get_cool(conn, bid)
        remain = max(0, int(row["remain_sec"]) - max(0, int(body.seconds)))
        conn.execute("UPDATE cool_state SET remain_sec=? WHERE board_id=?", (remain, bid))
        # also gently cool temperature
        conn.execute(
            "UPDATE probes SET celsius = MAX(20.0, celsius - ?), at=? WHERE board_id=? AND alive='是'",
            (max(1.0, body.seconds * 0.4), now(), bid),
        )
        th.maybe_auto_tier(conn, bid)
        th.add_event(conn, bid, "冷却滴答", f"剩余{remain}")
        # 普通冷却滴答是拍边界：它不会冒充急冷入口，也不会改急冷标记。
        _clear_pair_candidate(conn, bid)
        th.refresh_verify(conn, bid)
        return {"剩余秒": remain, "档位": th.get_tier(conn, bid), "最高": th.max_probe_c(conn, bid),
                "急冷标记": th.get_cool(conn, bid)["forced"], "旁证": "常冷11甲",
                "听法": _listen_text(conn)}


@router.get("/预算")
def get_budget():
    with db() as conn:
        bid = th.active_board_id(conn)
        left, cap = th.get_budget(conn, bid)
        return {"板芯": bid, "余量": left, "上限": cap, "听法": _listen_text(conn)}


@router.post("/预算/重置")
def reset_budget():
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT points_cap FROM budget WHERE board_id=?", (bid,)).fetchone()
        cap = int(row["points_cap"])
        conn.execute("UPDATE budget SET points_left=? WHERE board_id=?", (cap, bid))
        # 重置是新一拍：清掉配对候选与「急冷先成」守卫，避免把旧拍拖进新拍。
        conn.execute(
            "UPDATE cool_state SET pending_write_id=NULL, pending='否', state='无' WHERE board_id=?",
            (bid,),
        )
        conn.execute("DELETE FROM cool_undo WHERE board_id=?", (bid,))
        th.add_event(conn, bid, "预算重置", str(cap))
        th.refresh_verify(conn, bid)
        return {"余量": cap, "上限": cap}


@router.get("/板芯")
def list_boards():
    with db() as conn:
        rows = conn.execute("SELECT * FROM boards ORDER BY id").fetchall()
        return {"板芯": [row_dict(r) for r in rows]}


@router.post("/板芯/切换")
def switch_board(body: BoardIn):
    with db() as conn:
        exists = conn.execute("SELECT id FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not exists:
            raise HTTPException(404, "板芯不存在")
        conn.execute("UPDATE boards SET active='否'")
        conn.execute("UPDATE boards SET active='是' WHERE id=?", (body.board_id,))
        th.add_event(conn, body.board_id, "切板芯", "")
        th.refresh_verify(conn, body.board_id)
        return {"当前": body.board_id}


@router.get("/温规")
def get_rules():
    with db() as conn:
        rules = row_dict(th.get_rules(conn))
        rules["听法"] = _listen_text(conn)
        return {"温规": rules}


@router.post("/温规")
def set_rules(body: RulesIn):
    with db() as conn:
        cur = th.get_rules(conn)
        if body.listening is not None and body.listening not in th.LISTENS:
            raise HTTPException(400, f"未知听法：{body.listening}，只可 {th.LISTENS}")
        if cur and cur["frozen"] == "是" and body.frozen != "否":
            if body.up_celsius is not None or body.down_celsius is not None or body.cool_seconds is not None or body.write_cost is not None:
                raise HTTPException(400, "冻结中拒改阈值")
        fields = []
        vals = []
        for k in ("up_celsius", "down_celsius", "cool_seconds", "write_cost", "frozen", "listening"):
            v = getattr(body, k)
            if v is not None:
                fields.append(f"{k}=?")
                vals.append(v)
        if not fields:
            raise HTTPException(400, "无改动")
        conn.execute(f"UPDATE rules SET {', '.join(fields)} WHERE id=1", vals)
        bid = th.active_board_id(conn)
        th.add_event(conn, bid, "改温规", ",".join(fields))
        th.refresh_verify(conn, bid)
        rules = row_dict(th.get_rules(conn))
        rules["听法"] = _listen_text(conn)
        return {"温规": rules}


@router.get("/烫迹")
def list_events():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM events WHERE board_id=? ORDER BY id DESC LIMIT 50", (bid,)
        ).fetchall()
        return {"板芯": bid, "事件": [row_dict(r) for r in rows], "听法": _listen_text(conn)}


@router.get("/半烫")
def list_inflight():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM inflight WHERE board_id=? ORDER BY id DESC", (bid,)
        ).fetchall()
        return {"板芯": bid, "在途": [row_dict(r) for r in rows]}


@router.post("/半烫/开始")
def inflight_start(body: InflightIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        tier = th.get_tier(conn, bid)
        cur = conn.execute(
            "SELECT id FROM inflight WHERE board_id=? AND state='在途' LIMIT 1", (bid,)
        ).fetchone()
        if cur:
            raise HTTPException(400, "已有半烫在途")
        conn.execute(
            "INSERT INTO inflight(board_id, payload, state, tier_at_start, at) VALUES (?,?,?,?,?)",
            (bid, body.payload, "在途", tier, now()),
        )
        th.add_event(conn, bid, "半烫开始", body.payload)
        th.refresh_verify(conn, bid)
        row = conn.execute(
            "SELECT * FROM inflight WHERE board_id=? AND state='在途'", (bid,)
        ).fetchone()
        return row_dict(row)


@router.post("/半烫/收口")
def inflight_finish(body: InflightFinishIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT * FROM inflight WHERE id=?", (body.id,)).fetchone()
        if not row or row["board_id"] != bid:
            raise HTTPException(404, "半烫行不存在")
        if row["state"] != "在途":
            raise HTTPException(400, "非在途")
        tier_now = th.get_tier(conn, bid)
        if body.success:
            applied = apply_write(conn, bid, row["payload"], "成功收口", "失败收口", "半烫收口")
            ok = str(applied["结果"]).startswith("成功")
            state = "成功收口" if ok else "失败收口"
            detail = f"起档{row['tier_at_start']}|现档{tier_now}|{applied['结果']}"
        else:
            state = "回退"
            detail = "主动失败"
        conn.execute("UPDATE inflight SET state=? WHERE id=?", (state, body.id))
        th.add_event(conn, bid, "半烫收口", f"{state}|{detail}")
        th.refresh_verify(conn, bid)
        return {"状态": state, "说明": detail, "现档": tier_now,
                "落点": th.landing_value(conn, bid), "听法": _listen_text(conn)}


@router.get("/烫核")
def get_verify():
    with db() as conn:
        bid = th.active_board_id(conn)
        th.refresh_verify(conn, bid)
        rows = conn.execute(
            "SELECT * FROM verify_proj WHERE board_id=? ORDER BY id", (bid,)
        ).fetchall()
        return {
            "板芯": bid,
            "投影": [row_dict(r) for r in rows],
            "档位": th.get_tier(conn, bid),
            "最高": th.max_probe_c(conn, bid),
            "预算": th.get_budget(conn, bid),
            "落点": th.landing_value(conn, bid),
            "听法": _listen_text(conn),
        }


@router.get("/急冷")
def get_force_cool():
    with db() as conn:
        bid = th.active_board_id(conn)
        row = th.get_cool(conn, bid)
        return {
            "板芯": bid,
            "急冷": row_dict(row),
            "听法": _listen_text(conn),
            "核对": _force_check_cells(conn, bid),
        }


def _force_check_cells(conn: sqlite3.Connection, bid: int) -> dict:
    cool = th.get_cool(conn, bid)
    landing = th.landing_value(conn, bid)
    left, _cap = th.get_budget(conn, bid)
    max_before = cool["max_before"] if cool is not None else None
    max_after = cool["max_after"] if cool is not None and cool["max_after"] is not None else None
    drop = (float(max_before) - float(max_after)) if (max_before is not None and max_after is not None) else 0.0
    return {
        "写前余量": cool["pre_left"] if cool is not None else None,
        "落点有无": "有" if landing is not None else "无",
        "落点": landing,
        "急冷标记": cool["forced"] if cool is not None else "否",
        "余量现值": left,
        "最高降幅": round(drop, 2),
        "听法": _listen_text(conn),
    }


@router.post("/急冷/半截")
def force_cool_begin():
    with db() as conn:
        bid = th.active_board_id(conn)
        tier_before = th.get_tier(conn, bid)
        out = th.begin_force_cool(conn, bid)
        th.refresh_verify(conn, bid)
        return _force_begin_response(conn, bid, out, tier_before)


@router.post("/急冷/确认")
def force_cool_confirm():
    with db() as conn:
        bid = th.active_board_id(conn)
        tier_before = th.get_tier(conn, bid)
        out = th.confirm_force_cool(conn, bid, success=True)
        th.refresh_verify(conn, bid)
        return _force_confirm_response(conn, bid, out, tier_before)


@router.post("/急冷/中止")
def force_cool_abort():
    with db() as conn:
        bid = th.active_board_id(conn)
        tier_before = th.get_tier(conn, bid)
        out = th.confirm_force_cool(conn, bid, success=False)
        th.refresh_verify(conn, bid)
        return _force_fail_response(conn, bid, out, tier_before)


@router.post("/急冷")
def force_cool(body: ForceIn | None = None):
    mode = (body.mode if body else None) or ""
    with db() as conn:
        bid = th.active_board_id(conn)
        tier_before = th.get_tier(conn, bid)
        if mode in ("半截", "begin", "half"):
            out = th.begin_force_cool(conn, bid)
            th.refresh_verify(conn, bid)
            return _force_begin_response(conn, bid, out, tier_before)
        if mode in ("失败", "fail", "abort", "中止"):
            cool = th.get_cool(conn, bid)
            if cool is not None and cool["pending"] != "是":
                th.begin_force_cool(conn, bid)
            out = th.confirm_force_cool(conn, bid, success=False)
            th.refresh_verify(conn, bid)
            return _force_fail_response(conn, bid, out, tier_before)
        if mode in ("确认", "confirm"):
            out = th.confirm_force_cool(conn, bid, success=True)
            th.refresh_verify(conn, bid)
            return _force_confirm_response(conn, bid, out, tier_before)
        # 默认：一次执行到底（半截开拍 → 确认成功），同拍许写按打断回退。
        out = th.confirm_force_cool(conn, bid, success=True)
        th.refresh_verify(conn, bid)
        return _force_confirm_response(conn, bid, out, tier_before)


def _force_begin_response(conn, bid, out, tier_before=None):
    cool = th.get_cool(conn, bid)
    return {
        "板芯": bid,
        "状态": out.get("状态"),
        "半截": "是" if cool is not None and cool["pending"] == "是" else "否",
        "急冷标记": cool["forced"] if cool is not None else "否",
        "风扇": cool["fan"] if cool is not None else "怠速",
        "冷却": row_dict(cool),
        "打断": out.get("打断"),
        "落点": th.landing_value(conn, bid),
        "核算": _force_check_cells(conn, bid),
        "最高": th.max_probe_c(conn, bid),
        "档位": th.get_tier(conn, bid),
        "档位前": tier_before if tier_before is not None else th.get_tier(conn, bid),
        "听法": _listen_text(conn),
    }


def _force_confirm_response(conn, bid, out, tier_before=None):
    cool = th.get_cool(conn, bid)
    return {
        "板芯": bid,
        "状态": out.get("状态"),
        "急冷标记": cool["forced"] if cool is not None else "否",
        "风扇": cool["fan"] if cool is not None else "怠速",
        "冷却": row_dict(cool),
        "最高": th.max_probe_c(conn, bid),
        "最高前": out.get("最高前"),
        "最高后": out.get("最高后"),
        "落点": th.landing_value(conn, bid),
        "档位": th.get_tier(conn, bid),
        "档位前": tier_before if tier_before is not None else th.get_tier(conn, bid),
        "打断": out.get("打断"),
        "核算": _force_check_cells(conn, bid),
        "听法": _listen_text(conn),
    }


def _force_fail_response(conn, bid, out, tier_before=None):
    cool = th.get_cool(conn, bid)
    return {
        "板芯": bid,
        "状态": out.get("状态"),
        "急冷标记": cool["forced"] if cool is not None else "否",
        "风扇": cool["fan"] if cool is not None else "怠速",
        "冷却": row_dict(cool),
        "最高": th.max_probe_c(conn, bid),
        "落点": th.landing_value(conn, bid),
        "档位": th.get_tier(conn, bid),
        "档位前": tier_before if tier_before is not None else th.get_tier(conn, bid),
        "核算": _force_check_cells(conn, bid),
        "听法": _listen_text(conn),
    }
