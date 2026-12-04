"""决策引擎：输入局面，输出目标阵容和本回合每一步操作。

- target.py：给每套阵容估预期名次，选目标阵容；
- turn.py：按剧本和统计节奏决定升级、D 牌、存钱、买卖、合装备、选海克斯。
"""

from __future__ import annotations

import dataclasses

from ..knowledge import load_knowledge
from ..playbook import load_playbooks
from ..state import GameState
from .target import CompOption, evaluate
from .turn import GRADE_VALUE, Action, TurnPlan, plan_turn

# 海克斯本身的强度（不看阵容）折算成名次：OP 比 B 大约好 0.3 名
GRADE_WEIGHT = 0.1


def _best(options: list[CompOption], comp_card=None) -> CompOption | None:
    if comp_card is not None:
        return next((o for o in options if o.card is comp_card), None)
    return next((o for o in options if o.excluded is None), None)


def advise(state: GameState, augment_choices: list[str] | None = None, comp: str | None = None, top: int = 5):
    """返回 (候选阵容列表, 本回合计划)。comp 指定目标阵容时不自动选择。

    有海克斯三选一时，对每个选项假设"拿了它"重新评估所有阵容，选
    "拿了之后最佳阵容的预期名次 − 海克斯评级加成" 最小的那个。
    """
    kn = load_knowledge(state.set_number)
    pbs = load_playbooks(state.set_number)
    card = kn.comp(comp) if comp else None
    if augment_choices is None:
        augment_choices = state.augment_choices or None
    pick = None
    if augment_choices:
        trials = []
        for name in augment_choices:
            try:
                a = kn.augment(name)
            except KeyError:
                continue
            st = dataclasses.replace(state, augments=list(state.augments) + [a.name_zh], augment_choices=[])
            opts = evaluate(kn, pbs, st)
            best = _best(opts, card)
            if best is None:
                continue
            grade = GRADE_VALUE.get(a.grade or "", 1.0)
            if "HeroAugment" in a.key and not any(r["key"] == a.key for r in best.card.requirements) \
                    and not (best.playbook and a.key in best.playbook.open["augments"]) \
                    and not any(g.key in a.champions for g in best.goals):
                # 专属海克斯的评级是"玩这个英雄时"的强度；最佳阵容不用这个英雄时不算评级加成
                grade = GRADE_VALUE["C"]
            value = best.score - GRADE_WEIGHT * grade
            trials.append((value, a, st, opts, best))
        if trials:
            trials.sort(key=lambda t: t[0])
            value, a, st, opts, best = trials[0]
            others = "；".join(f"{t[1].name_zh}→{t[4].name} {t[0]:.2f}" for t in trials[1:])
            why = f"评级 {a.grade or '无'}，拿了之后最佳阵容 {best.name}，综合 {value:.2f}" + (f"（其他：{others}）" if others else "")
            pick = (a.name_zh, why)
            state, options, chosen = st, opts, best
    if pick is None:
        options = evaluate(kn, pbs, state)
        chosen = _best(options, card)
    return options, plan_turn(kn, state, chosen, augment_choices if pick is None else None, pick)


__all__ = ["Action", "CompOption", "TurnPlan", "advise", "evaluate", "plan_turn"]
