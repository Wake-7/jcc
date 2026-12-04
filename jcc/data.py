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
        """显示名：重名棋子用"名字(羁绊)"形式的别名，其余用中文名。"""
        for a in self.aliases:
            if a.startswith(self.name_zh + "("):
                return a
        return self.name_zh


@dataclass
class SetData:
    set_number: int
    version: str
    rules: dict
    champions: dict[str, Champion]
    traits: dict[str, dict]
    items: dict[str, dict]
    augments: dict[str, dict]
    aliases: dict[str, dict[str, str]] = field(default_factory=dict, repr=False)
    _name_index: dict[str, list[str]] = field(default_factory=dict, repr=False)

    # ---------- 规则表 ----------
    def pool_size(self, cost: int) -> int | None:
        return self.rules["pool_size_per_champion"].get(str(cost))

    def shop_odds(self, level: int) -> list[float]:
        """返回该等级 1/2/3/4/5 费的概率（0–1）。"""
        return [p / 100 for p in self.rules["shop_odds"][str(level)]]

    def shop_tier(self, cost: int) -> int:
        """棋子在商店里归入哪一档。7 费解锁后暂按 5 费档计算（rules.json 的 shop_tier）。"""
        return int(self.rules.get("shop_tier", {}).get(str(cost), cost))

    def cost_odds(self, level: int, cost: int) -> float:
        tier = self.shop_tier(cost)
        if not 1 <= tier <= 5:
            return 0.0
        return self.shop_odds(level)[tier - 1]

    def star_copies(self, star: int) -> int:
        return self.rules["star_copies"][str(star)]

    def shop_champions(self, unlocked: set[str] | frozenset[str] = frozenset()) -> list[Champion]:
        """会出现在某个玩家商店里的棋子：不需要解锁或已经解锁的棋子（7 费解锁后归入 5 费档）。"""
        return [
            c
            for c in self.champions.values()
            if 1 <= self.shop_tier(c.cost) <= 5 and (not c.unlockable or c.key in unlocked)
        ]

    def item_key(self, name_or_key: str) -> str | None:
        if name_or_key in self.items:
            return name_or_key
        name_or_key = self.aliases.get("items", {}).get(name_or_key.strip(), name_or_key)
        n = _norm(name_or_key)
        for k, it in self.items.items():
            if n in (_norm(it.get("name_zh") or ""), _norm(it.get("name_en") or "")):
                return k
        return None

    def trait_key(self, name_or_key: str) -> str | None:
        if name_or_key in self.traits:
            return name_or_key
        name_or_key = self.aliases.get("traits", {}).get(name_or_key.strip(), name_or_key)
        n = _norm(name_or_key)
        for k, t in self.traits.items():
            if n in (_norm(t.get("name_zh") or ""), _norm(t.get("name_en") or "")):
                return k
        return None

    # ---------- 查找 ----------
    def champion(self, name_or_key: str) -> Champion:
        if name_or_key in self.champions:
            return self.champions[name_or_key]
        name_or_key = self.aliases.get("champions", {}).get(name_or_key.strip(), name_or_key)
        keys = self._name_index.get(_norm(name_or_key), [])
        if len(keys) == 1:
            return self.champions[keys[0]]
        if not keys:
            n = _norm(name_or_key)
            near = [c.display for c in self.champions.values()
                    if n and (n in _norm(c.name_zh) or n in _norm(c.name_en) or any(n in _norm(a) for a in c.aliases))]
            raise KeyError(f"找不到棋子：{name_or_key}" + (f"，是不是：{'、'.join(near[:8])}" if near else ""))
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
    # datatft 的俗称和搜索名（如"蜘蛛""风男"）作为额外别名
    extra_aliases: dict[str, list[str]] = {}
    if (d / "datatft.json").exists():
        for key, info in read("datatft")["champions"].items():
            extra_aliases[key] = info["aliases"]
    key_aliases = {"DA_Ahri19": "DA_19_Ahri", "DA_SeraphineIndie19": "DA_Seraphine19_Indie"}
    for src, dst in key_aliases.items():
        if src in extra_aliases:
            extra_aliases[dst] = extra_aliases.pop(src)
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
            aliases=tuple(c["aliases"]) + tuple(a for a in extra_aliases.get(c["key"], []) if a not in c["aliases"]),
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
        aliases=read("aliases") if (d / "aliases.json").exists() else {},
        _name_index=index,
    )
