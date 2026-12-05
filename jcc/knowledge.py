"""知识层：阵容运营卡片、海克斯评级和标签。

数据来自 data/s<赛季>/stats/（tools/fetch_opgg_stats.py 生成），全部是 OP.GG 统计的真实对局。
海克斯标签用规则从描述文字里提取（羁绊、棋子、装备关联 + 关键词分类），结果确定、可复查。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from pathlib import Path

from .data import DATA_ROOT, PinyinIndex, SetData, load_set

STYLE_NAMES = {True: "追三星", False: "运营"}


@dataclass
class CompUnit:
    key: str
    star: int
    core: bool
    role: str | None
    items: list[str]


@dataclass
class CompCard:
    id: str
    name: str
    tier: str
    avg_placement: float
    top4_rate: float
    win_rate: float
    games: int
    final_level: int
    roll_level: int
    is_reroll: bool
    difficulty: int
    requirements: list[dict]
    units: list[CompUnit]
    traits: list[dict]
    guide: dict = field(default_factory=dict)

    @property
    def style(self) -> str:
        return f"{self.roll_level}级{STYLE_NAMES[self.is_reroll]}" if self.is_reroll else f"{self.final_level}级{STYLE_NAMES[False]}"

    @property
    def core_units(self) -> list[CompUnit]:
        return [u for u in self.units if u.core]

    @property
    def carry(self) -> CompUnit | None:
        for u in self.units:
            if u.role == "carry":
                return u
        return self.core_units[0] if self.core_units else None

    def star_targets(self) -> list[tuple[str, int]]:
        """要追的星级：优先用 cardBoard（D 牌时的目标），没有就用核心棋子的星级。"""
        slots = (self.guide.get("card_board") or {}).get("slots") or []
        out = [(s["key"], s["target_star"]) for s in slots if s.get("target_star") and not s.get("flex")]
        if out:
            return out
        return [(u.key, u.star) for u in self.core_units]

    @property
    def completion(self) -> dict:
        """成型数据（几级追几星、成型率、平均 D 牌金币、卡点棋子）。部分阵容没有，返回空字典。"""
        comp = self.guide.get("completion") or {}
        return comp if comp.get("level") is not None else {}

    @property
    def timeline(self) -> list[dict]:
        return self.guide.get("timeline") or []

    @property
    def core_components(self) -> list[dict]:
        return self.guide.get("core_components") or []

    def item_priority(self, unit_key: str) -> dict | None:
        for p in self.guide.get("item_priority") or []:
            if p["unit"] == unit_key:
                return p
        return None


@dataclass
class AugmentInfo:
    key: str
    name_zh: str
    tier: str | None  # silver / gold / prismatic
    grade: str | None  # OP / S / A / B / C（OP.GG 评级）
    description: str
    categories: list[str]
    traits: list[str]
    champions: list[str]
    items: list[str]


_CATEGORY_RULES = [
    ("经济", r"金币|利息|战利品|赚"),
    ("经验", r"经验"),
    ("刷新", r"刷新"),
    ("装备", r"装备|锻造器|拆卸器|重铸器|纹章|成装|手套"),
    ("棋子", r"获得\d*个.{0,12}弈子|一组弈子|复制器|获得1个【"),
    ("战斗属性", r"生命值|护甲|魔抗|攻击速度|法术加成|物理加成|伤害|护盾|治疗|晕眩"),
    ("强化符文", r"强化符文"),
]


def _tag_augment(sd: SetData, a: dict, grade: str | None) -> AugmentInfo:
    desc = a.get("description_zh") or ""
    names = re.findall(r"【([^】]+)】", desc)
    trait_by_name = {t["name_zh"]: k for k, t in sd.traits.items()}
    item_by_name = {i["name_zh"]: k for k, i in sd.items.items() if i.get("name_zh")}
    traits, champs, items = [], [], []
    for n in names:
        if n in trait_by_name:
            traits.append(trait_by_name[n])
            continue
        if n in item_by_name:
            ik = item_by_name[n]
            items.append(ik)
            t = sd.items[ik].get("trait")
            if t:
                traits.append(t)
            continue
        try:
            champs.append(sd.champion(n).key)
        except KeyError:
            pass
    # 英雄专属海克斯：键里带棋子名，例如 DA_Renekton19_HeroAugment
    m = re.match(r"DA_([A-Za-z]+19)_HeroAugment", a["key"])
    if m and f"DA_{m.group(1)}" in sd.champions:
        champs.append(f"DA_{m.group(1)}")
    cats = [name for name, pat in _CATEGORY_RULES if re.search(pat, desc)]
    if traits:
        cats.append("羁绊")
    if not cats:
        cats.append("其他")
    dedup = lambda xs: list(dict.fromkeys(xs))
    return AugmentInfo(
        key=a["key"],
        name_zh=a.get("name_zh") or a["key"],
        tier=a.get("tier"),
        grade=grade,
        description=desc,
        categories=dedup(cats),
        traits=dedup(traits),
        champions=dedup(champs),
        items=dedup(items),
    )


@dataclass
class Knowledge:
    sd: SetData
    meta: dict
    comps: list[CompCard]
    augments: dict[str, AugmentInfo]
    # Riot 排位对局统计（tools/riot_stats.py 生成，没有时为空）：units / items / unit_items / levels / traits
    riot: dict = field(default_factory=dict)
    # Riot 排位回测里每套阵容的实测（tools/backtest.py 生成）：阵容 id → {n, riot_avg, opgg_avg, ...}
    riot_comps: dict = field(default_factory=dict)

    def unit_item_stats(self, unit_key: str, min_n: int = 30) -> list[tuple[str, dict, float]]:
        """某棋子带各件装备的 Riot 统计，按收缩后的名次差排序（越小越好）。

        样本少的名次差不可靠，按 n / (n + 50) 收缩到 0。
        """
        out = []
        for it, d in (self.riot.get("unit_items", {}).get(unit_key) or {}).items():
            if d["n"] >= min_n:
                out.append((it, d, d["delta"] * d["n"] / (d["n"] + 50)))
        return sorted(out, key=lambda x: x[2])

    def comp(self, query: str) -> CompCard:
        """按 id、id 前缀、完整名字或名字片段查找。阵容名可能重名（同名不同打法），重名时报歧义。"""
        q = query.strip()
        for c in self.comps:
            if c.id == q:
                return c
        hits = [c for c in self.comps if c.name == q] or [c for c in self.comps if q in c.name]
        if len(q) >= 6:
            hits = hits or [c for c in self.comps if c.id.startswith(q)]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise KeyError(f"找不到阵容：{query}")
        options = "；".join(f"{c.name}（{c.style}，平均名次 {c.avg_placement:.2f}，id {c.id[:8]}）" for c in hits)
        raise KeyError(f"阵容 {query} 有多个匹配，请用 id 前缀指定：{options}")

    @cached_property
    def _augment_pinyin(self) -> PinyinIndex:
        return PinyinIndex({k: [a.name_zh] for k, a in self.augments.items()})

    def augment(self, query: str) -> AugmentInfo:
        if query in self.augments:
            return self.augments[query]
        hits = [a for a in self.augments.values() if a.name_zh == query]
        if not hits and len(query.strip()) >= 2:  # 名字片段太短（如单个字母）容易误配，不做模糊匹配
            hits = [a for a in self.augments.values() if query in a.name_zh]
        if not hits and len(query.strip()) >= 2:  # 拼音：首字母 fszh、全拼、同音字
            hits = [self.augments[k] for k in self._augment_pinyin.lookup(query)]
        if not hits and len(query.strip()) >= 4 and (k := self._augment_pinyin.resolve(query)):  # 读音很接近（语音识别错字）
            hits = [self.augments[k]]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            near = [n for r, _, n in self._augment_pinyin.closest(query) if r >= 0.5]
            raise KeyError(f"找不到海克斯：{query}" + (f"，是不是：{'、'.join(near)}" if near else ""))
        raise KeyError(f"海克斯名 {query} 有歧义：" + "、".join(a.name_zh for a in hits[:10]))


def _disambiguate(sd, comps: list[CompCard]) -> None:
    """OP.GG 偶尔有同名阵容（如"天才 玛尔扎哈"标准版和双玛尔扎哈版）：给多出来的棋子加后缀区分，
    例如"天才 玛尔扎哈（双玛尔扎哈）"；分不出来的加 id 前缀。棋子最少的那套保留原名。"""
    from collections import Counter, defaultdict

    groups = defaultdict(list)
    for c in comps:
        groups[c.name].append(c)
    for name, cards in groups.items():
        if len(cards) < 2:
            continue
        counts = {c.id: Counter(u.key for u in c.units) for c in cards}
        for c in cards:
            others = Counter()
            for o in cards:
                if o is not c:
                    others |= counts[o.id]
            extra = counts[c.id] - others
            if extra:
                c.name = name + "（" + "、".join(
                    ("双" if counts[c.id][k] >= 2 else "+") + sd.champions[k].display for k in extra) + "）"
        seen = Counter(c.name for c in cards)
        for c in cards:
            if seen[c.name] > 1:
                c.name = f"{c.name}（{c.id[:6]}）"


@lru_cache(maxsize=None)
def load_knowledge(set_number: int = 19, root: Path | None = None) -> Knowledge:
    sd = load_set(set_number, root)
    d = (root or DATA_ROOT) / f"s{set_number}" / "stats"

    def read(name: str):
        return json.loads((d / f"{name}.json").read_text(encoding="utf-8"))

    comps = []
    for c in read("comps"):
        comps.append(
            CompCard(
                id=c["id"],
                name=c["name"],
                tier=c["tier"],
                avg_placement=c["stats"]["avg_placement"],
                top4_rate=c["stats"]["top4_rate"],
                win_rate=c["stats"]["win_rate"],
                games=c["stats"]["games"],
                final_level=c["final_level"],
                roll_level=c["roll_level"],
                is_reroll=c["is_reroll"],
                difficulty=c["difficulty"],
                requirements=c["requirements"],
                units=[CompUnit(u["key"], u["star"], u["core"], u["role"], u["items"]) for u in c["units"]],
                traits=c["traits"],
                guide=c.get("guide") or {},
            )
        )
    _disambiguate(sd, comps)
    grades = {g["key"]: g["grade"] for g in read("augment_grades")}
    augments = {a["key"]: _tag_augment(sd, a, grades.get(a["key"])) for a in sd.augments.values()}
    riot = read("riot") if (d / "riot.json").exists() else {}
    riot_comps = {r["id"]: r for r in read("backtest")["comps"]} if (d / "backtest.json").exists() else {}
    return Knowledge(sd=sd, meta=read("meta"), comps=comps, augments=augments, riot=riot, riot_comps=riot_comps)
