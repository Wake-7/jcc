"""决策引擎共用的工具：回合换算、金币预估、命中概率近似。"""

from __future__ import annotations

import math
import re

from ..data import SetData
from ..econ import interest, streak_bonus

ROUNDS_STAGE1 = 4  # 1 阶段 1-1 到 1-4
ROUNDS_PER_STAGE = 7  # 之后每个阶段 7 个回合


def stage_index(stage: str) -> int:
    """把 "3-2" 换成从 0 开始的回合序号；只写阶段（如 "4"）时取该阶段第 1 回合。"""
    m = re.match(r"^(\d)(?:-(\d))?$", stage.strip())
    if not m:
        raise ValueError(f"回合格式不对：{stage}")
    s, r = int(m.group(1)), int(m.group(2) or 1)
    if s == 1:
        return r - 1
    return ROUNDS_STAGE1 + (s - 2) * ROUNDS_PER_STAGE + (r - 1)


def stage_name(index: int) -> str:
    if index < ROUNDS_STAGE1:
        return f"1-{index + 1}"
    i = index - ROUNDS_STAGE1
    return f"{i // ROUNDS_PER_STAGE + 2}-{i % ROUNDS_PER_STAGE + 1}"


def project_gold(sd: SetData, gold: int, stage: str, until: str, streak: int = 0) -> tuple[int, int]:
    """从当前回合存钱到 until 回合（不含）时的金币和经过的回合数。按每回合拿基础收入、利息、连胜连败奖励估算。"""
    now, end = stage_index(stage), stage_index(until)
    g = gold
    for i in range(now, end):
        name = stage_name(i)
        table = sd.rules["round_base_gold"]
        g += table.get(name, table["default"]) + interest(sd, g) + streak_bonus(sd, streak)
    return g, max(0, end - now)


def poisson_at_least(k: int, lam: float) -> float:
    """泊松分布 P(X ≥ k)。"""
    if k <= 0:
        return 1.0
    if lam <= 0:
        return 0.0
    term, cdf = math.exp(-lam), 0.0
    for i in range(k):
        cdf += term
        term *= lam / (i + 1)
    return max(0.0, 1.0 - cdf)


HP_DANGER = {2: 0, 3: 40, 4: 30, 5: 20, 6: 15, 7: 10}


def hp_danger(stage: str, hp: int) -> bool:
    """血量是否低到需要提前 D 牌稳血（经验阈值：3 阶段 40、4 阶段 30、5 阶段 20……）。"""
    s = int(stage.split("-")[0])
    return hp <= HP_DANGER.get(s, 10)
