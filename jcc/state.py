"""局面数据结构：AI 每一步决策的输入。

JSON 格式示例见 examples/state_3-2.json。棋子可以用中文名、英文名、别名或键来写。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .data import SetData, load_set


@dataclass
class Unit:
    key: str
    star: int = 1
    items: list[str] = field(default_factory=list)


@dataclass
class Opponent:
    name: str = ""
    hp: int | None = None
    units: list[Unit] = field(default_factory=list)  # 棋盘 + 备战席上能看到的棋子


@dataclass
class GameState:
    stage: str  # 例如 "3-2"
    level: int
    xp: int  # 当前等级内已有经验
    gold: int
    hp: int
    board: list[Unit] = field(default_factory=list)
    bench: list[Unit] = field(default_factory=list)
    shop: list[str | None] = field(default_factory=list)  # 当前商店 5 格，空格或已买的写 null
    augments: list[str] = field(default_factory=list)
    item_components: list[str] = field(default_factory=list)
    unlocked: set[str] = field(default_factory=set)  # 本人已解锁的棋子键
    opponents: list[Opponent] = field(default_factory=list)
    streak: int = 0  # 正数连胜，负数连败
    opening_event: str | None = None  # 本局开局事件，例如"更便宜的等级"
    augment_choices: list[str] = field(default_factory=list)  # 本回合海克斯三选一的选项
    set_number: int = 19

    # ---------- 派生信息 ----------
    @property
    def stage_number(self) -> int:
        return int(self.stage.split("-")[0])

    def my_units(self) -> list[Unit]:
        return self.board + self.bench

    def unlocked_keys(self) -> set[str]:
        """已解锁的棋子：填写的解锁列表 + 自己已经拥有的棋子（拥有就说明解锁了）。"""
        return set(self.unlocked) | {u.key for u in self.my_units()}

    def can_reach_11(self, sd: SetData) -> bool:
        """是否携带了能开启 11 级的装备（S19：国风的【异兽绘卷】）。"""
        special = sd.rules.get("special_levels", {}).get("11")
        if not special:
            return False
        need = special["requires_item"]
        return any(sd.item_key(i) == need for u in self.my_units() for i in u.items)

    def owned_copies(self, sd: SetData, key: str) -> int:
        return sum(sd.star_copies(u.star) for u in self.my_units() if u.key == key)

    def held_copies_all(self, sd: SetData) -> dict[str, int]:
        """所有玩家（自己 + 能看到的对手）持有的每个棋子的张数。"""
        held: dict[str, int] = {}
        units = list(self.my_units())
        for o in self.opponents:
            units += o.units
        for u in units:
            held[u.key] = held.get(u.key, 0) + sd.star_copies(u.star)
        return held

    def remaining_pool(self, sd: SetData) -> dict[str, int]:
        """卡池里每个棋子还剩几张。只能扣掉看得见的棋子：对手商店里的、对手没展示的都扣不到。"""
        held = self.held_copies_all(sd)
        pool = {}
        for c in sd.champions.values():
            size = sd.pool_size(c.cost)
            if size is None:
                continue
            pool[c.key] = max(0, size - held.get(c.key, 0))
        return pool

    # ---------- 读写 ----------
    @classmethod
    def from_dict(cls, d: dict, sd: SetData | None = None) -> "GameState":
        sd = sd or load_set(d.get("set", 19))

        def unit(u) -> Unit:
            if isinstance(u, str):
                return Unit(sd.champion(u).key)
            return Unit(sd.champion(u["unit"]).key, u.get("star", 1), list(u.get("items", [])))

        return cls(
            stage=d["stage"],
            level=d["level"],
            xp=d.get("xp", 0),
            gold=d["gold"],
            hp=d.get("hp", 100),
            board=[unit(u) for u in d.get("board", [])],
            bench=[unit(u) for u in d.get("bench", [])],
            shop=[sd.champion(s).key if s else None for s in d.get("shop", [])],
            augments=list(d.get("augments", [])),
            item_components=list(d.get("item_components", [])),
            unlocked={sd.champion(u).key for u in d.get("unlocked", [])},
            opponents=[
                Opponent(o.get("name", ""), o.get("hp"), [unit(u) for u in o.get("units", [])])
                for o in d.get("opponents", [])
            ],
            streak=d.get("streak", 0),
            opening_event=d.get("opening_event"),
            augment_choices=list(d.get("augment_choices", [])),
            set_number=sd.set_number,
        )

    def to_dict(self, sd: SetData) -> dict:
        """转回局面 JSON（中文名），from_dict 的逆操作。"""

        def unit(u: Unit) -> dict:
            d = {"unit": sd.champions[u.key].display, "star": u.star}
            if u.items:
                d["items"] = list(u.items)
            return d

        d = {
            "set": self.set_number, "stage": self.stage, "level": self.level, "xp": self.xp, "gold": self.gold,
            "hp": self.hp, "streak": self.streak,
            "board": [unit(u) for u in self.board], "bench": [unit(u) for u in self.bench],
            "shop": [sd.champions[k].display if k else None for k in self.shop],
            "augments": list(self.augments), "item_components": list(self.item_components),
            "unlocked": [sd.champions[k].display for k in sorted(self.unlocked)],
        }
        if self.opponents:
            d["opponents"] = [{"name": o.name, **({"hp": o.hp} if o.hp is not None else {}),
                               "units": [unit(u) for u in o.units]} for o in self.opponents]
        if self.opening_event:
            d["opening_event"] = self.opening_event
        if self.augment_choices:
            d["augment_choices"] = list(self.augment_choices)
        return d

    @classmethod
    def load(cls, path: str | Path, sd: SetData | None = None) -> "GameState":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")), sd)
