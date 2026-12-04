"""商店模型：每个格子先按等级概率抽费用档，再在该档剩余卡池里按张数抽棋子。

近似假设（和社区 D 牌计算器一致）：
- 同一次刷新的 5 个格子相互独立，都按刷新前的卡池计算；
- 对手在你 D 牌期间不买卡；对手商店里展示的、没展示的棋子扣不到；
- 某费用档卡池被抽空时，真实游戏会改抽其他档，这里直接当作抽空（影响极小）。
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from .data import SetData


@dataclass
class ShopModel:
    sd: SetData
    level: int
    pool: dict[str, int]  # 每个棋子剩余张数
    eligible: frozenset[str]  # 会出现在本人商店的棋子键

    @classmethod
    def build(cls, sd: SetData, level: int, pool: dict[str, int], unlocked: set[str] | frozenset[str] = frozenset()):
        eligible = frozenset(c.key for c in sd.shop_champions(unlocked))
        return cls(sd, level, dict(pool), eligible)

    def tier_total(self, tier: int) -> int:
        """某个商店档位（1–5）里本人可见卡池的总张数。7 费解锁后计入 5 费档。"""
        return sum(
            n
            for k, n in self.pool.items()
            if k in self.eligible and self.sd.shop_tier(self.sd.champions[k].cost) == tier
        )

    def slot_prob(self, key: str, removed: int = 0, removed_same_cost: int = 0) -> float:
        """一个商店格子出现该棋子的概率。removed* 表示 D 牌过程中自己又买走的张数（同档位合计）。"""
        if key not in self.eligible:
            return 0.0
        c = self.sd.champions[key].cost
        mine = self.pool.get(key, 0) - removed
        total = self.tier_total(self.sd.shop_tier(c)) - removed_same_cost
        if mine <= 0 or total <= 0:
            return 0.0
        return self.sd.cost_odds(self.level, c) * mine / total

    def prob_seen_in_roll(self, key: str) -> float:
        """一次刷新里至少出现一张的概率。"""
        p = self.slot_prob(key)
        return 1 - (1 - p) ** self.sd.rules["shop_slots"]

    def expected_per_roll(self, key: str) -> float:
        return self.slot_prob(key) * self.sd.rules["shop_slots"]

    # ---------- 抽样（用于蒙特卡洛验证） ----------
    def sample_shop(self, rng: random.Random, pool: dict[str, int] | None = None) -> list[str | None]:
        pool = self.pool if pool is None else pool
        odds = self.sd.shop_odds(self.level)
        by_cost: dict[int, list[tuple[str, int]]] = {}
        for k in self.eligible:
            n = pool.get(k, 0)
            if n > 0:
                by_cost.setdefault(self.sd.shop_tier(self.sd.champions[k].cost), []).append((k, n))
        shop = []
        for _ in range(self.sd.rules["shop_slots"]):
            cost = rng.choices(range(1, 6), weights=odds)[0]
            units = by_cost.get(cost)
            if not units:
                shop.append(None)
                continue
            keys, weights = zip(*units)
            shop.append(rng.choices(keys, weights=weights)[0])
        return shop
