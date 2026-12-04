from __future__ import annotations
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


def reset_state(landing: str | None = "甲", temp: float = 74.5, forced: str = "否", fan: str = "怠速") -> None:
    client.post("/api/温规", json={"listening": "打断"})
    client.post("/api/预算/重置")
    conn = sqlite3.connect(DB)
    conn.execute("DELETE FROM store_kv WHERE board_id=1 AND key='样本'")
    if landing is not None:
        conn.execute(
            "INSERT INTO store_kv(board_id, key, value) VALUES (1, '样本', ?)", (landing,)
        )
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
        "landing_kind": writes["落点有无"],
        "forced": cool["forced"],
        "fan": cool["fan"],
        "pending": cool["pending"],
        "max": round(client.get("/api/探温").json()["最高"], 2),
        "tier": client.get("/api/档位").json()["档位"],
    }


def last_write() -> dict:
    return client.get("/api/许写").json()["回执"][0]


def event_kinds() -> list[str]:
    return [e["kind"] for e in client.get("/api/烫迹").json()["事件"]]


def write(payload: str = "急冷子") -> dict:
    return client.post("/api/许写", json={"payload": payload}).json()


def force(mode: str = "") -> dict:
    body = {"mode": mode} if mode else {}
    return client.post("/api/急冷", json=body).json()


def test_same_beat_write_then_force_listens_to_interrupt() -> None:
    reset_state()
    before = snap()
    assert write()["结果"].startswith("成功")
    mid = snap()
    assert mid["budget"] == before["budget"] - 5
    out = force()
    after = snap()

    assert out["状态"] == "成功"
    assert after["budget"] == before["budget"], "余量须回写前可核值"
    assert after["landing"] == before["landing"], "落点不得留下急冷子"
    assert after["forced"] == "是"
    assert after["max"] < before["max"], "急冷须把温度打下去"
    assert out["核算"]["最高降幅"] > 0
    assert last_write()["interrupted"] == "是"
    assert last_write()["result"].startswith("失败")
    assert "急冷打断" in event_kinds()


def test_force_then_late_write_is_interrupted() -> None:
    reset_state()
    out = force()
    assert out["状态"] == "成功"
    before = snap()
    first = write()
    assert first["结果"].startswith("失败")
    assert first["打断"] == "是"
    after = snap()
    assert after["budget"] == before["budget"]
    assert after["landing"] == before["landing"]
    # 守卫只拦紧随其后的那一笔；冷却滴答是拍边界，之后恢复常规许写。
    client.post("/api/冷却/滴答", json={"seconds": 1})
    assert write("新写甲")["结果"].startswith("成功")


def test_half_force_failure_restores_whole_beat() -> None:
    reset_state()
    before = snap()
    assert write()["结果"].startswith("成功")
    assert client.post("/api/急冷/半截", json={}).json()["状态"] == "进行中"
    out = client.post("/api/急冷/中止", json={}).json()
    after = snap()
    assert out["状态"] == "失败"
    assert after["budget"] == before["budget"]
    assert after["landing"] == before["landing"]
    assert after["forced"] == before["forced"]
    assert abs(after["max"] - before["max"]) < 1e-9
    assert last_write()["interrupted"] == "是"


def test_write_during_unconfirmed_half_is_rejected() -> None:
    reset_state()
    before = snap()
    client.post("/api/急冷/半截", json={})
    assert write()["结果"].startswith("失败")
    mid = snap()
    assert mid["budget"] == before["budget"]
    assert mid["landing"] == before["landing"]
    client.post("/api/急冷/中止", json={})
    after = snap()
    assert after["budget"] == before["budget"]
    assert after["landing"] == before["landing"]
    assert after["forced"] == before["forced"]


def test_force_first_then_half_write_then_confirm() -> None:
    reset_state()
    client.post("/api/急冷/半截", json={})
    assert write()["结果"].startswith("失败")
    out = client.post("/api/急冷/确认", json={}).json()
    after = snap()
    assert out["状态"] == "成功"
    assert after["budget"] == 100
    assert after["landing"] == ["甲"] or after["landing"] == []
    assert after["forced"] == "是"


def test_coolant_tick_is_not_force_entry() -> None:
    reset_state()
    before = snap()
    out = client.post("/api/冷却/滴答", json={"seconds": 1}).json()
    assert out["急冷标记"] == before["forced"]
    assert "常冷" in out["旁证"]
    assert write()["结果"].startswith("成功")


def test_subcore_untouched_by_main_beat() -> None:
    reset_state()
    client.post("/api/板芯/切换", json={"board_id": 2})
    sub_before = snap()
    client.post("/api/板芯/切换", json={"board_id": 1})
    write()
    force()
    client.post("/api/板芯/切换", json={"board_id": 2})
    sub_after = snap()
    assert sub_after["budget"] == sub_before["budget"]
    assert sub_after["landing"] == sub_before["landing"]
    assert sub_after["forced"] == sub_before["forced"]
    client.post("/api/板芯/切换", json={"board_id": 1})


def test_second_identical_beat_does_not_flip_listening() -> None:
    reset_state()
    for _ in range(2):
        write()
        out = force()
        after = snap()
        assert out["状态"] == "成功"
        assert after["budget"] == 100
        assert after["landing"] == ["甲"] or after["landing"] == []
        assert last_write()["result"].startswith("失败")
        assert last_write()["interrupted"] == "是"


def test_projection_follows_listening_conclusion() -> None:
    reset_state()
    write()
    force()
    proj = client.get("/api/烫核").json()["投影"][0]["projection"]
    assert "打断=是" in proj
    assert "落点=" in proj


def test_five_cells_readable_after_restart() -> None:
    reset_state()
    write()
    force()
    fresh = TestClient(app)
    cells = fresh.get("/api/急冷").json()["核对"]
    for key in ("写前余量", "落点有无", "急冷标记", "余量现值", "最高降幅"):
        assert key in cells
    assert cells["听法"] == "听急冷打断许写"
