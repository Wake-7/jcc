"""经济、经验、扣血规则。数值全部来自 data/s<赛季>/rules.json。"""

from __future__ import annotations

from .data import SetData


def interest(sd: SetData, gold: int) -> int:
    r = sd.rules["interest"]
    return min(gold // 10 * r["per_10_gold"], r["max"])


def streak_bonus(sd: SetData, streak: int) -> int:
    """streak 为正表示连胜场数，为负表示连败场数，两者同一张表。"""
    n = abs(streak)
    if n < 2:
        return 0
    table = {int(k): v for k, v in sd.rules["streak_bonus"].items() if not k.startswith("_")}
    return table[min(n, max(table))]


def base_round_gold(sd: SetData, stage_round: str) -> int:
    table = sd.rules["round_base_gold"]
    return table.get(stage_round, table["default"])


def round_income(sd: SetData, gold: int, stage_round: str, streak: int, won: bool) -> int:
    """一个回合结束后拿到的金币（不含战利品、海克斯等额外收入）。"""
    return (
        base_round_gold(sd, stage_round)
        + interest(sd, gold)
        + streak_bonus(sd, streak)
        + (sd.rules["pvp_win_gold"] if won else 0)
    )


def xp_to_next(sd: SetData, level: int, can_reach_11: bool = False, opening_event: str | None = None) -> int | None:
    """从 level 升到下一级所需经验；已到上限返回 None。

    can_reach_11：携带【异兽绘卷】（国风羁绊的特殊规则）时，10 级可以继续升到 11 级，需要 999 经验。
    opening_event：本局开局事件，例如"更便宜的等级"会让每一级所需经验减少 2。
    """
    if level >= sd.rules["max_level"]:
        special = sd.rules.get("special_levels", {}).get(str(level + 1))
        if can_reach_11 and special:
            return special[f"xp_required_at_{level}"]
        return None
    base = sd.rules["xp_to_next_level"][str(level)]
    effect = sd.rules.get("opening_event_effects", {}).get(opening_event or "", {})
    delta = effect.get("xp_to_next_level_delta", 0)
    return max(0, base + delta) if base > 0 else base


def gold_to_level(
    sd: SetData, level: int, xp: int, target_level: int, can_reach_11: bool = False, opening_event: str | None = None
) -> int:
    """从 (level, xp) 直接买经验升到 target_level 要花多少金币（不计每回合自然获得的经验）。"""
    buy = sd.rules["buy_xp"]
    need = 0
    lv, cur = level, xp
    while lv < target_level:
        step = xp_to_next(sd, lv, can_reach_11, opening_event)
        if step is None:
            raise ValueError(f"无法升到 {target_level} 级")
        need += step - cur
        cur = 0
        lv += 1
    buys = -(-need // buy["xp"])  # 向上取整
    return buys * buy["gold"]


def player_damage(sd: SetData, stage: int, surviving_units: int) -> int:
    """输掉一场后玩家扣的血：阶段基础伤害 + 每个存活敌方棋子 1 点（按 OP.GG 公式）。"""
    d = sd.rules["damage"]
    last = max(d["stage_base"], key=int)
    base = d["stage_base"].get(str(stage), d["stage_base"][last])
    return base + surviving_units * d["per_surviving_unit"]
