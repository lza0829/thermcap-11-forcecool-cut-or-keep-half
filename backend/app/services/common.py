from __future__ import annotations
from datetime import datetime, timezone


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def row_dict(row) -> dict:
    return dict(row) if row is not None else {}


TIERS = ("全速", "降频", "只读", "停写")

# 急冷子：由急冷入口写入的落点载荷。它出现在落点且急冷标记为是，
# 即视为“许写已落点却被急冷事后清掉/覆盖”，属红线错账。
FORCE_CHILD = "急冷子"

# 常冷 11 甲：普通冷却滴答夹具的旁证串。它只走冷却滴答，不点急冷，
# 字数与载荷必须和急冷子不同，不能被当成急冷入口。
COOL_PROOF_11 = "常冷11甲"

# 听法：一次只听一种。同拍急冷与许写只能在两种口径里选一个。
LISTEN_INTERRUPT = "打断"      # 听急冷打断许写
LISTEN_WRITE_FIRST = "先完成"  # 听许写先完成
LISTENS = (LISTEN_INTERRUPT, LISTEN_WRITE_FIRST)
LISTEN_TEXT = {
    LISTEN_INTERRUPT: "听急冷打断许写",
    LISTEN_WRITE_FIRST: "听许写先完成",
}
