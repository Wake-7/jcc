"""选目标阵容：每套阵容估一个"预期名次"，越小越好。

预期名次 = 成型概率 × 成型时的平均名次 + (1 − 成型概率) × 没成型的平均名次（OP.GG 统计），
再按装备、海克斯、开局条件、被抢卡情况加减。成型概率用泊松近似快速估算
（选定阵容后，D 牌建议用 jcc/rolldown.py 的精确计算）。
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field

from ..data import SetData
from ..econ import gold_to_level
from ..knowledge import AugmentInfo, CompCard, Knowledge
from ..playbook import Playbook, Playbooks, match_comp
from ..shop import ShopModel
from ..state import GameState
from .common import poisson_at_least, project_gold, stage_index, stage_name

AD_COMPONENTS = {"DA_Component_BFSword", "DA_Component_RecurveBow", "DA_Component_SparringGloves"}
AP_COMPONENTS = {"DA_Component_NeedlesslyLargeRod", "DA_Component_TearOfTheGoddess"}
# 转阵容的代价：现有棋子和目标阵容不重合时，场面变弱、多掉血。
# 按阶段加权（2 阶段不算，3 阶段一半，4 阶段全算，之后越晚越贵：剩下的回合少、血少、钱要用来补强），
# 完全不重合时 4 阶段 +SWITCH_COST 名。
SWITCH_COST = 0.8
# OP.GG 成型率的缩放。Riot KR 排位回测（docs/backtest.md）里实测成型率平均比 OP.GG 低约 0.26（样本段位较低），
# 先保持 1.0（按 OP.GG），由验证题库扫描决定是否下调。
REACH_SCALE = 1.0
# 阵容强度混入 Riot 排位实测（独立样本），权重 RIOT_BLEND × n / (n + RIOT_PRIOR_N)，见 _riot_correction。
# 回测显示两边的阵容名次只部分一致、OP.GG 成型率偏高；取一半作为折中，可由验证题库扫描调整。
RIOT_BLEND = 0.5
RIOT_PRIOR_N = 300
SWITCH_WEIGHT = {2: 0.0, 3: 0.5, 4: 1.0, 5: 1.5}
SWITCH_WEIGHT_LATE = 2.0  # 6 阶段起

# 各打法的"成型回合"：低费追三星 4-1 前后，6 级追三星和速 8 在 4-2 前后，7 级追三星和速 9 在 5-1 前后
DEADLINE = {"fast8": "4-2", "fast9": "5-1", "fast10": "5-3"}
REROLL_DEADLINE = {4: "4-1", 5: "4-1", 6: "4-2", 7: "5-1", 8: "5-1"}


def deadline_of(style: str, roll_level: int) -> str:
    return REROLL_DEADLINE.get(roll_level, "4-2") if style == "reroll" else DEADLINE[style]


@dataclass
class TargetGoal:
    key: str
    star: int
    have: int  # 已持有张数
    want: int  # 目标星级需要的张数
    p: float = 0.0


@dataclass
class CompOption:
    card: CompCard
    playbook: Playbook | None
    style: str  # reroll / fast8 / fast9 / fast10
    roll_level: int
    goals: list[TargetGoal]
    p_reach: float = 0.0  # 主 C 达到目标星级的概率（OP.GG 的"成型"主要看主 C）
    p_all: float = 0.0  # 所有目标都达到的概率
    base: float = 0.0  # 只按成型概率算的预期名次
    score: float = 0.0  # 加减调整后的预期名次
    adjustments: list[tuple[str, float]] = field(default_factory=list)
    excluded: str | None = None

    @property
    def name(self) -> str:
        return self.card.name

    @property
    def style_text(self) -> str:
        if self.style == "reroll":
            return f"{self.roll_level} 级追三星"
        return {"fast8": "速 8", "fast9": "速 9", "fast10": "速 10"}[self.style]


def comp_style(card: CompCard) -> str:
    if card.is_reroll:
        return "reroll"
    return {8: "fast8", 9: "fast9", 10: "fast10"}.get(card.final_level, "fast8" if card.final_level < 8 else "fast10")


def _goals(sd: SetData, state: GameState, card: CompCard, pb: Playbook | None) -> list[TargetGoal]:
    """要追的棋子：有剧本用剧本的核心（"二选一"时取已持有张数多的），否则用卡片的目标星级，最多 3 个。"""
    if pb is not None:
        pairs = [(g.unit, g.star) for g in pb.core]
        if pb.core_any:
            pairs = [max(pairs, key=lambda x: state.owned_copies(sd, x[0]))]
    else:
        pairs = card.star_targets()
        carry = card.carry.key if card.carry else None
        pairs.sort(key=lambda x: x[0] != carry)
    out, seen = [], set()
    for key, star in pairs:
        if key in seen or key not in sd.champions:
            continue
        seen.add(key)
        out.append(TargetGoal(key, star, state.owned_copies(sd, key), sd.star_copies(star)))
    return out[:3]


def _poisson_reach(sd: SetData, state: GameState, option: CompOption, haves: list[int], pool: dict[str, int],
                   use_shop: bool = True) -> list[float]:
    """用泊松近似估计到成型回合为止每个目标达到星级的概率。"""
    now = stage_index(state.stage)
    deadline = deadline_of(option.style, option.roll_level)
    # 已经到了成型回合，也至少还有两个回合的收入可以用来 D 牌
    end = max(stage_index(deadline), now + 2)
    gold, rounds = project_gold(sd, state.gold, state.stage, stage_name(end), state.streak)
    # 升到 D 牌等级的花费（扣掉这段时间每回合自然获得的经验）
    level_cost = 0
    if option.roll_level > state.level and option.roll_level <= sd.rules["max_level"]:
        passive = sd.rules["passive_xp_per_round"] * rounds
        level_cost = max(0, gold_to_level(sd, state.level, state.xp + passive, option.roll_level,
                                          opening_event=state.opening_event))
    unlocked = state.unlocked_keys() | {g.key for g in option.goals if sd.champions[g.key].unlockable}
    # 等级只能升不能降：已经超过 D 牌等级时按当前等级的概率算
    shop = ShopModel.build(sd, min(max(option.roll_level, state.level), 11), pool, unlocked)
    buy_cost = sum(max(0, g.want - h) * sd.champions[g.key].cost for g, h in zip(option.goals, haves))
    rolls = max(0.0, (gold - level_cost - buy_cost) / sd.rules["reroll_cost"])
    out = []
    for g, h in zip(option.goals, haves):
        # 当前商店里的目标棋子直接算进来
        in_shop = sum(1 for k in state.shop if k == g.key) if use_shop else 0
        need = max(0, g.want - h - in_shop)
        if pool.get(g.key, 0) < need:
            out.append(0.0)
        else:
            out.append(poisson_at_least(need, rolls * sd.rules["shop_slots"] * shop.slot_prob(g.key)))
    return out


def _typical_copies(sd: SetData, option: CompOption, goal: TargetGoal, now: int) -> float:
    """玩这套阵容的玩家在当前回合平均持有这个棋子几张。

    有 OP.GG 时间线时取出场率 × 星级张数；这套阵容没有时间线时，假设从 2-1 到成型回合线性推进。
    """
    card = option.card
    key = goal.key
    if not card.timeline:
        start, end = stage_index("2-1"), stage_index(deadline_of(option.style, option.roll_level))
        frac = min(1.0, max(0.0, (now - start) / max(1, end - start)))
        return goal.want * frac
    # 时间线每一项是"到达 L 级的回合"和"在 L 级结束时"的棋子星级，所以当前进度
    # 在上一项（上一级结束）和当前项（这一级结束）之间按时间插值。
    def copies(entry) -> float:
        for u in entry.get("units") or []:
            if u["key"] == key:
                return (u.get("rate") or 0) * sd.star_copies(u.get("star") or 1)
        return 0.0

    entries = [t for t in card.timeline if t.get("stage")]
    cur = None
    for i, t in enumerate(entries):
        if stage_index(t["stage"]) <= now:
            cur = i
    if cur is None:
        return 0.0
    prev = copies(entries[cur - 1]) if cur > 0 else 0.0
    if cur + 1 < len(entries):
        a, b = stage_index(entries[cur]["stage"]), stage_index(entries[cur + 1]["stage"])
        frac = min(1.0, (now - a) / max(1, b - a))
    else:
        frac = 1.0
    return prev + (copies(entries[cur]) - prev) * frac


def _style_reach_rate(cards: list[CompCard], style: str) -> float | None:
    """同打法阵容的平均成型率，给没有成型统计的阵容当基准。"""
    rates = [c.completion["reach_rate"] for c in cards
             if comp_style(c) == style and c.completion.get("reach_rate") is not None]
    return sum(rates) / len(rates) if rates else None


def _reach_probability(sd: SetData, state: GameState, option: CompOption, fallback_rate: float | None = None) -> float:
    """主 C 达到目标星级的概率。

    有 OP.GG 成型率时以它为基准（它包含了胜场金币、海克斯、法球等模型里没有的收入），
    再乘以"你的情况 / 同阵容玩家此时的典型情况"的比值：你的情况按实际持有张数和看得到的卡池算，
    典型情况按 OP.GG 时间线里此时的平均持有张数、卡池全满算。没有成型率时直接用模型估计。
    """
    now = stage_index(state.stage)
    pool = state.remaining_pool(sd)
    ours = _poisson_reach(sd, state, option, [g.have for g in option.goals], pool)
    full = {k: sd.pool_size(c.cost) or 0 for k, c in sd.champions.items()}
    typical = [round(_typical_copies(sd, option, g, now)) for g in option.goals]
    ref = _poisson_reach(sd, state, option, typical, full, use_shop=False)
    base = option.card.completion.get("reach_rate") or fallback_rate
    if base is not None:
        base *= REACH_SCALE
    for g, p, r in zip(option.goals, ours, ref):
        if g.have >= g.want:
            g.p = 1.0  # 已经达成
        elif base is None or r < 0.05:
            g.p = p
        else:
            ratio = min(2.0, max(0.1, p / r))
            g.p = min(0.98, base * ratio)
    option.p_all = 1.0
    for g in option.goals:
        option.p_all *= g.p
    return option.goals[0].p


def _riot_correction(opt: CompOption, rc: dict, reached: float, stalled: float) -> tuple[float, str]:
    """按样本量混入 Riot 排位实测，返回 (名次修正量, 说明)。

    权重 w = RIOT_BLEND × n / (n + RIOT_PRIOR_N)。有成型统计时混合三项：成型率（按比例缩放你的成型概率）、
    成型时名次、没成型时名次，修正量 = 混合后的预期名次 − 只用 OP.GG 的预期名次；没有时只混合平均名次。
    OP.GG 的成型率只统计"玩成了这套阵容"的玩家，偏高（回测里平均高约 30 个百分点），所以成型率也要混。
    """
    w = RIOT_BLEND * rc["n"] / (rc["n"] + RIOT_PRIOR_N)
    r_hit, r_miss = rc.get("riot_reached_avg"), rc.get("riot_stalled_avg")
    o_reach, r_reach = rc.get("opgg_reach"), rc.get("riot_reach")
    if r_hit is None or r_miss is None or not o_reach or r_reach is None:
        shift = w * (rc["riot_avg"] - rc["opgg_avg"])
        return shift, f"Riot 排位实测平均名次 {rc['riot_avg']:.2f}（{rc['n']} 人次，OP.GG {rc['opgg_avg']:.2f}）"
    p = opt.p_reach
    if p < 1.0:
        p = min(1.0, p * ((1 - w) * o_reach + w * r_reach) / o_reach)
    hit = (1 - w) * reached + w * r_hit
    miss = (1 - w) * stalled + w * r_miss
    shift = p * hit + (1 - p) * miss - opt.base
    return shift, (f"Riot 排位实测：成型率 {r_reach:.0%}（OP.GG {o_reach:.0%}），成型/没成型名次 {r_hit:.2f}/{r_miss:.2f}"
                   f"（{rc['n']} 人次）")


def _owned_augments(kn: Knowledge, state: GameState) -> list[AugmentInfo]:
    out = []
    for a in state.augments:
        try:
            out.append(kn.augment(a))
        except KeyError:
            pass
    return out


def evaluate(kn: Knowledge, pbs: Playbooks | None, state: GameState, min_games: int = 1000) -> list[CompOption]:
    sd = kn.sd
    augments = _owned_augments(kn, state)
    aug_keys = {a.key for a in augments}
    components = [sd.item_key(c) or c for c in state.item_components]
    playbook_for = {}
    if pbs is not None:
        for pb in pbs.items:
            card, _ = match_comp(pb, kn.comps)
            if card is not None:
                # 同一张卡片可能对应多个剧本（如两套薇恩），取开启条件更符合的那个，暂取第一个
                playbook_for.setdefault(card.id, pb)

    options = []
    for card in kn.comps:
        if card.games < min_games:
            continue
        pb = playbook_for.get(card.id)
        style = comp_style(card)
        roll_level = card.roll_level if card.is_reroll else (card.completion.get("level") or min(card.final_level, 9))
        opt = CompOption(card, pb, style, roll_level, _goals(sd, state, card, pb))
        if not opt.goals:
            continue

        # 必需的专属海克斯
        for r in card.requirements:
            if r["type"] == "augment" and r["key"] not in aug_keys:
                if augments:
                    opt.excluded = f"需要海克斯【{r['name']}】"
                else:
                    opt.adjustments.append((f"需要拿到海克斯【{r['name']}】", 1.0))
            if r["type"] == "emblem":
                has = r["key"] in components or "DA_Component_Spatula" in components
                if not has:
                    opt.adjustments.append((f"最好有{r['name']}", 0.3))

        opt.p_reach = _reach_probability(sd, state, opt, _style_reach_rate(kn.comps, style))
        perf = card.guide.get("performance") or {}
        reached = perf.get("reached_avg_placement") or card.avg_placement - 0.4
        stalled = perf.get("stalled_avg_placement") or card.avg_placement + 0.8
        opt.base = opt.p_reach * reached + (1 - opt.p_reach) * stalled

        rc = kn.riot_comps.get(card.id)
        if rc and RIOT_BLEND:
            shift, label = _riot_correction(opt, rc, reached, stalled)
            if abs(shift) >= 0.02:
                opt.adjustments.append((label, round(shift, 3)))

        # 需要解锁的目标棋子
        for g in opt.goals:
            c = sd.champions[g.key]
            if c.unlockable and g.key not in state.unlocked_keys():
                # 解锁条件只有英文原文（OP.GG），完整显示，不截断
                cond = "；".join(re.sub(r"^Unlock level: (\d+)$", r"\1 级起可解锁", x) for x in c.unlock_condition)
                opt.adjustments.append((f"{c.display}需要解锁（{cond}）", 0.2))

        # 血量：速 9 / 速 10 要扛到后期，血量低时不利
        from .common import hp_danger
        top_level = 9 if style == "fast9" else 10
        if style in ("fast9", "fast10") and state.level < top_level and (hp_danger(state.stage, state.hp) or state.hp < 60 and stage_index(state.stage) >= stage_index("3-1")):
            opt.adjustments.append((f"血量 {state.hp}，速 {style[-1] if style == 'fast9' else '10'} 要扛到后期", 0.3))

        # 阵容延续度：自己现有的棋子里有多少属于这套阵容
        w = SWITCH_WEIGHT.get(int(state.stage.split("-")[0]), SWITCH_WEIGHT_LATE)
        if w > 0:
            comp_keys = [u.key for u in card.units]
            owned = {u.key for u in state.my_units()}
            overlap = len(set(comp_keys) & owned) / max(1, min(len(comp_keys), len(owned)))
            if overlap < 1:
                opt.adjustments.append((f"现有棋子重合 {overlap * 100:.0f}%（转阵容代价）", round(w * SWITCH_COST * (1 - overlap), 3)))

        # 已有海克斯和阵容的关联
        unit_keys = {u.key for u in card.units}
        trait_keys = {t["key"] for t in card.traits}
        bonus = 0.0
        for a in augments:
            if set(a.traits) & trait_keys or set(a.champions) & unit_keys:
                bonus += 0.3
        if bonus:
            opt.adjustments.append(("已有海克斯契合", -min(bonus, 0.6)))

        # 散件契合度
        need = {c["key"]: c["copies"] for c in card.core_components}
        if components and need:
            matched = sum(min(components.count(k), n) for k, n in need.items())
            fit = matched / min(len(components), sum(need.values()))
            delta = perf.get("item_placement_delta") or 0.5
            opt.adjustments.append((f"散件契合 {fit * 100:.0f}%", round(-0.5 * delta * fit, 3)))

        # 剧本的开启条件（前期棋子、物理/法系装备）
        if pb is not None:
            owned = [u for u in pb.open["units"] if state.owned_copies(sd, u) >= 2]
            if owned:
                opt.adjustments.append(("前期棋子符合剧本开启条件", -0.1 * min(len(owned), 3)))
            it = pb.open["item_type"]
            if it and components:
                ad = sum(c in AD_COMPONENTS for c in components)
                ap = sum(c in AP_COMPONENTS for c in components)
                if (it == "AD" and ad > ap) or (it == "AP" and ap > ad):
                    opt.adjustments.append((f"{'物理' if it == 'AD' else '法系'}装备多", -0.15))
                elif (it == "AD" and ap > ad) or (it == "AP" and ad > ap):
                    opt.adjustments.append((f"装备类型不符（需要{'物理' if it == 'AD' else '法系'}）", 0.15))

        # 被抢卡：对手持有主 C 两张以上视为同玩
        carry = opt.goals[0].key
        contesting = sum(1 for o in state.opponents if sum(sd.star_copies(u.star) for u in o.units if u.key == carry) >= 2)
        if contesting:
            # OP.GG 的被抢卡影响有时是负数（选择偏差），至少按 0.3 名计
            delta = max(perf.get("contest_placement_delta") or 0.7, 0.3)
            opt.adjustments.append((f"{contesting} 个对手在玩{sd.champions[carry].display}", round(delta * min(1.0, 0.5 * contesting), 3)))

        opt.score = opt.base + sum(v for _, v in opt.adjustments)
        options.append(opt)

    options.sort(key=lambda o: (o.excluded is not None, o.score))
    return options
