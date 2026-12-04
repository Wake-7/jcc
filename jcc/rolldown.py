"""D 牌命中率的精确计算（动态规划）。

问题：当前等级 L、金币 G，想追若干个目标棋子各到指定张数（比如三星要 9 张），
一直刷新直到全部追到，或者金币低于停手线。求追到的概率、剩余金币分布等。

做法：状态 = (剩余金币, 每个目标已买张数)。每次刷新花 2 金币，5 个格子的结果服从多项分布
（每个目标一个类别 + "其他"）。刷新后按目标优先级买需要的张数。买走的卡会从卡池里扣掉，
所以后面的命中概率会随之下降。每次刷新至少花 2 金币，状态有限，向前逐层推进即可。
"""

from __future__ import annotations

import itertools
import math
import random
from dataclasses import dataclass, field

from .shop import ShopModel


@dataclass
class Target:
    key: str
    want: int  # 目标总张数（自己已持有 + 要买的），二星 3 张、三星 9 张
    have: int = 0  # 已持有张数

    @property
    def need(self) -> int:
        return max(0, self.want - self.have)


@dataclass
class RolldownResult:
    p_all: float  # 所有目标都追到的概率
    p_each: list[float]  # 每个目标各自追到的概率
    expected_gold_left: float
    expected_rolls: float
    gold_left_dist: dict[int, float] = field(default_factory=dict)
    expected_copies: list[float] = field(default_factory=list)  # 每个目标期望买到的张数


def _compositions(total: int, parts: int):
    """所有长度为 parts、和不超过 total 的非负整数向量。"""
    for combo in itertools.product(range(total + 1), repeat=parts):
        if sum(combo) <= total:
            yield combo


def _multinomial_outcomes(probs: list[float], slots: int):
    """5 个格子里各目标出现次数的分布：[(hits 向量, 概率)]。"""
    p_other = max(0.0, 1.0 - sum(probs))
    out = []
    for hits in _compositions(slots, len(probs)):
        rest = slots - sum(hits)
        coef = math.factorial(slots) // math.factorial(rest)
        prob = p_other**rest
        for h, p in zip(hits, probs):
            coef //= math.factorial(h)
            prob *= p**h
        prob *= coef
        if prob > 0:
            out.append((hits, prob))
    return out


def _buy(hits, bought, needs, costs, gold):
    """按目标优先级买需要的张数。返回 (新的已买向量, 剩余金币)。"""
    bought = list(bought)
    for i, h in enumerate(hits):
        n = min(h, needs[i] - bought[i], gold // costs[i])
        if n > 0:
            bought[i] += n
            gold -= n * costs[i]
    return tuple(bought), gold


def rolldown(
    shop: ShopModel,
    gold: int,
    targets: list[Target],
    stop_gold: int = 0,
    current_shop: list[str | None] | None = None,
) -> RolldownResult:
    """精确计算 D 牌结果。stop_gold：金币低于"停手线 + 一次刷新费"时不再刷新（买卡不受限）。"""
    sd = shop.sd
    reroll = sd.rules["reroll_cost"]
    slots = sd.rules["shop_slots"]
    keys = [t.key for t in targets]
    if len(set(keys)) != len(keys):
        raise ValueError("目标棋子重复")
    needs = tuple(t.need for t in targets)
    costs = [sd.champions[k].cost for k in keys]  # 购买价格（7 费就是 7 金币）
    tiers = [sd.shop_tier(c) for c in costs]  # 商店档位（7 费解锁后归入 5 费档）

    # 当前商店里已有的目标先买
    bought0 = tuple(0 for _ in targets)
    if current_shop:
        hits = tuple(sum(1 for s in current_shop if s == k) for k in keys)
        bought0, gold = _buy(hits, bought0, needs, costs, gold)

    prob_cache: dict[tuple[int, ...], list] = {}

    def outcomes(bought):
        if bought not in prob_cache:
            probs = []
            for i, k in enumerate(keys):
                same_cost = sum(b for j, b in enumerate(bought) if tiers[j] == tiers[i])
                probs.append(shop.slot_prob(k, removed=bought[i], removed_same_cost=same_cost))
            prob_cache[bought] = _multinomial_outcomes(probs, slots)
        return prob_cache[bought]

    frontier: dict[tuple[int, tuple[int, ...]], float] = {(gold, bought0): 1.0}
    terminal: dict[tuple[int, tuple[int, ...]], float] = {}
    expected_rolls = 0.0
    while frontier:
        nxt: dict[tuple[int, tuple[int, ...]], float] = {}
        for (g, bought), p in frontier.items():
            done = all(b >= n for b, n in zip(bought, needs))
            if done or g - reroll < stop_gold:
                terminal[(g, bought)] = terminal.get((g, bought), 0.0) + p
                continue
            expected_rolls += p
            g2 = g - reroll
            for hits, q in outcomes(bought):
                nb, ng = _buy(hits, bought, needs, costs, g2)
                key = (ng, nb)
                nxt[key] = nxt.get(key, 0.0) + p * q
        frontier = nxt

    p_all = sum(p for (g, b), p in terminal.items() if all(x >= n for x, n in zip(b, needs)))
    p_each = [sum(p for (g, b), p in terminal.items() if b[i] >= needs[i]) for i in range(len(targets))]
    gold_dist: dict[int, float] = {}
    for (g, b), p in terminal.items():
        gold_dist[g] = gold_dist.get(g, 0.0) + p
    exp_copies = [sum(p * b[i] for (g, b), p in terminal.items()) for i in range(len(targets))]
    return RolldownResult(
        p_all=p_all,
        p_each=p_each,
        expected_gold_left=sum(g * p for g, p in gold_dist.items()),
        expected_rolls=expected_rolls,
        gold_left_dist=dict(sorted(gold_dist.items())),
        expected_copies=exp_copies,
    )


def rolldown_monte_carlo(
    shop: ShopModel,
    gold: int,
    targets: list[Target],
    stop_gold: int = 0,
    current_shop: list[str | None] | None = None,
    n: int = 20000,
    seed: int = 0,
) -> RolldownResult:
    """用真实的逐格抽样模拟同一个过程，用来验证动态规划。"""
    sd = shop.sd
    rng = random.Random(seed)
    reroll = sd.rules["reroll_cost"]
    keys = [t.key for t in targets]
    needs = [t.need for t in targets]
    costs = [sd.champions[k].cost for k in keys]

    all_hit = 0
    each = [0] * len(targets)
    gold_sum = 0
    rolls_sum = 0
    copies = [0] * len(targets)
    for _ in range(n):
        pool = dict(shop.pool)
        g = gold
        bought = [0] * len(targets)

        def take(shop_now):
            nonlocal g
            for i, k in enumerate(keys):
                h = sum(1 for s in shop_now if s == k)
                m = min(h, needs[i] - bought[i], g // costs[i])
                if m > 0:
                    bought[i] += m
                    g -= m * costs[i]
                    pool[k] -= m

        if current_shop:
            take(current_shop)
        while not all(b >= nd for b, nd in zip(bought, needs)) and g - reroll >= stop_gold:
            g -= reroll
            rolls_sum += 1
            take(shop.sample_shop(rng, pool))
        ok = [b >= nd for b, nd in zip(bought, needs)]
        all_hit += all(ok)
        for i in range(len(targets)):
            each[i] += ok[i]
            copies[i] += bought[i]
        gold_sum += g
    return RolldownResult(
        p_all=all_hit / n,
        p_each=[e / n for e in each],
        expected_gold_left=gold_sum / n,
        expected_rolls=rolls_sum / n,
        expected_copies=[c / n for c in copies],
    )
