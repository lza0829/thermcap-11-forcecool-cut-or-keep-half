from __future__ import annotations
"""听许写先完成口径：两听法覆盖要对齐。"""

import os
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
DB = os.environ["THERMCAP_DB"]


def set_listening(mode: str) -> None:
    r = client.post("/api/温规", json={"listening": mode})
    assert r.status_code == 200, r.text


def reset_state(landing: str | None = "甲", temp: float = 74.5, forced: str = "否", fan: str = "怠速", listen: str = "先完成") -> None:
    client.post("/api/温规", json={"listening": listen})
    client.post("/api/预算/重置")
    conn = sqlite3.connect(DB)
    conn.execute("DELETE FROM store_kv WHERE board_id=1 AND key='样本'")
    if landing is not None:
        conn.execute("INSERT INTO store_kv(board_id, key, value) VALUES (1, '样本', ?)", (landing,))
    conn.execute("UPDATE probes SET celsius=? WHERE board_id=1 AND name='壳温'", (temp - 2.5,))
    conn.execute("UPDATE probes SET celsius=? WHERE board_id=1 AND name='结温'", (temp,))
    conn.execute(
        "UPDATE cool_state SET forced=?, fan=?, pending='否', state='无', pending_write_id=NULL, "
        "max_before=NULL, max_after=NULL, pre_left=NULL WHERE board_id=1",
        (forced, fan),
    )
    conn.execute("DELETE FROM cool_undo WHERE board_id=1")
    conn.execute("DELETE FROM events WHERE board_id=1")
    conn.commit()
    conn.close()


def snap() -> dict:
    writes = client.get("/api/许写").json()
    cool = client.get("/api/冷却").json()["冷却"]
    return {
        "budget": client.get("/api/预算").json()["余量"],
        "landing": [r["value"] for r in writes["落点"]],
        "forced": cool["forced"],
        "fan": cool["fan"],
        "max": round(client.get("/api/探温").json()["最高"], 2),
        "tier": client.get("/api/档位").json()["档位"],
    }


def write(payload: str = "急冷子") -> dict:
    return client.post("/api/许写", json={"payload": payload}).json()


def force(mode: str = "") -> dict:
    return client.post("/api/急冷", json={"mode": mode} if mode else {}).json()


def last_write() -> dict:
    return client.get("/api/许写").json()["回执"][0]


def events() -> list[dict]:
    return client.get("/api/烫迹").json()["事件"]


def test_listening_switch_persists() -> None:
    set_listening("先完成")
    rules = client.get("/api/温规").json()["温规"]
    assert rules["listening"] == "先完成"
    assert rules["听法"] == "听许写先完成"
    set_listening("打断")
    assert client.get("/api/温规").json()["温规"]["listening"] == "打断"
    assert client.get("/api/温规").json()["温规"]["听法"] == "听急冷打断许写"


def test_invalid_listening_rejected() -> None:
    r = client.post("/api/温规", json={"listening": "都听"})
    assert r.status_code == 400


def test_write_first_same_beat_keeps_landing_and_budget() -> None:
    set_listening("先完成")
    reset_state(None)
    before = snap()
    w = write()
    assert w["结果"].startswith("成功"), w
    assert snap()["budget"] == before["budget"] - 5
    assert snap()["landing"] == ["急冷子"]
    out = force()
    after = snap()
    assert out["状态"] == "成功"
    # 急冷只改探温/风扇/急冷标记，不撤已成功落点、不暗补已扣预算
    assert after["landing"] == ["急冷子"], "已成功落点不得被急冷清掉"
    assert after["budget"] == before["budget"] - 5, "已扣预算不得暗补"
    assert after["forced"] == "是"
    assert after["max"] < before["max"]
    assert last_write()["result"].startswith("成功")
    assert last_write()["interrupted"] == "否"
    kinds = [e["kind"] for e in events()]
    assert "急冷打断" not in kinds, "听先完成侧不应出现急冷打断句"
    set_listening("打断")


def test_write_first_half_fail_restores_temps_only() -> None:
    set_listening("先完成")
    reset_state(None)
    before = snap()
    w = write()
    assert w["结果"].startswith("成功")
    mid = snap()
    client.post("/api/急冷/半截", json={})
    out = client.post("/api/急冷/中止", json={}).json()
    after = snap()
    assert out["状态"] == "失败"
    # 半截失败：温度与标记回拍前；已成功落点与扣点不撤
    assert after["max"] == before["max"]
    assert after["forced"] == before["forced"]
    assert after["landing"] == mid["landing"], "已成功落点不得被半截失败撤掉"
    assert after["budget"] == mid["budget"], "已扣预算不得暗补"
    assert last_write()["result"].startswith("成功")
    set_listening("打断")


def test_write_first_force_before_write_then_write_succeeds() -> None:
    set_listening("先完成")
    reset_state(None)
    # 先急冷成功，再补按许写：听先完成下许写照样可按拍前档位与余量成功落点
    out = force()
    assert out["状态"] == "成功"
    before = snap()
    w = write()
    after = snap()
    assert w["结果"].startswith("成功"), w
    assert after["budget"] == before["budget"] - 5
    assert after["landing"] == ["急冷子"]
    set_listening("打断")


def test_two_modes_do_not_interfere_across_switch() -> None:
    # 听打断拍：许写被回退
    reset_state(None, listen="打断")
    write()
    force()
    a = snap()
    assert a["landing"] == [] and a["budget"] == 100
    # 切到听先完成：同构拍，许写保留
    reset_state(None, listen="先完成")
    write()
    force()
    b = snap()
    assert b["landing"] == ["急冷子"] and b["budget"] == 95
    set_listening("打断")
