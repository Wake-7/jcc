"""加载某个赛季的数据（data/s<赛季>/），提供按名字/键查找棋子等功能。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

DATA_ROOT = Path(__file__).resolve().parent.parent / "data"


@dataclass(frozen=True)
class Champion:
    key: str
    name_en: str
    name_zh: str
    cost: int
    traits: tuple[str, ...]
    unlockable: bool
    unlock_condition: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()

    @property
    def display(self) -> str:
        return self.aliases[0] if self.aliases and _is_zh(self.aliases[0]) else self.name_zh


def _is_zh(s: str) -> bool:
    return any("一" <= ch <= "鿿" for ch in s)


@dataclass
class SetData:
    set_number: int
    version: str
    rules: dict
    champions: dict[str, Champion]
    traits: dict[str, dict]
    items: dict[str, dict]
    augments: dict[str, dict]
    _name_index: dict[str, list[str]] = field(default_factory=dict, repr=False)

    # ---------- 规则表 ----------
    def pool_size(self, cost: int) -> int | None:
        return self.rules["pool_size_per_champion"].get(str(cost))

    def shop_odds(self, level: int) -> list[float]:
        """返回该等级 1/2/3/4/5 费的概率（0–1）。"""
        return [p / 100 for p in self.rules["shop_odds"][str(level)]]

    def cost_odds(self, level: int, cost: int) -> float:
        if not 1 <= cost <= 5:
            return 0.0
        return self.shop_odds(level)[cost - 1]

    def star_copies(self, star: int) -> int:
        return self.rules["star_copies"][str(star)]

    def shop_champions(self, unlocked: set[str] | frozenset[str] = frozenset()) -> list[Champion]:
        """会出现在某个玩家商店里的棋子：1–5 费，且不需要解锁或已经解锁。"""
        return [
            c
            for c in self.champions.values()
            if 1 <= c.cost <= 5 and (not c.unlockable or c.key in unlocked)
        ]

    # ---------- 查找 ----------
    def champion(self, name_or_key: str) -> Champion:
        if name_or_key in self.champions:
            return self.champions[name_or_key]
        keys = self._name_index.get(_norm(name_or_key), [])
        if len(keys) == 1:
            return self.champions[keys[0]]
        if not keys:
            raise KeyError(f"找不到棋子：{name_or_key}")
        options = "、".join(self.champions[k].display for k in keys)
        raise KeyError(f"棋子名 {name_or_key} 有歧义，请用：{options}")


def _norm(s: str) -> str:
    return s.strip().lower().replace("（", "(").replace("）", ")").replace(" ", "")


@lru_cache(maxsize=None)
def load_set(set_number: int = 19, root: Path | None = None) -> SetData:
    d = (root or DATA_ROOT) / f"s{set_number}"

    def read(name: str):
        return json.loads((d / f"{name}.json").read_text(encoding="utf-8"))

    meta, rules = read("meta"), read("rules")
    champions = {}
    index: dict[str, list[str]] = {}
    for c in read("champions"):
        ch = Champion(
            key=c["key"],
            name_en=c["name_en"],
            name_zh=c["name_zh"],
            cost=c["cost"],
            traits=tuple(c["traits"]),
            unlockable=c["unlockable"],
            unlock_condition=tuple(c["unlock_condition"]),
            aliases=tuple(c["aliases"]),
        )
        champions[ch.key] = ch
        for name in {ch.name_zh, ch.name_en, *ch.aliases}:
            index.setdefault(_norm(name), []).append(ch.key)

    return SetData(
        set_number=set_number,
        version=meta["version"],
        rules=rules,
        champions=champions,
        traits={t["key"]: t for t in read("traits")},
        items={i["key"]: i for i in read("items")},
        augments={a["key"]: a for a in read("augments")},
        _name_index=index,
    )
