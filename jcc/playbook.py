"""运营剧本：从玩家文字攻略里抽取的结构化打法（什么时候升几级、D 到什么为止、卡多少利息）。

数据在 data/s<赛季>/guides/playbooks.json，由 LLM 从 datatft 热门阵容的攻略文字抽取
（格式见 docs/playbook-extraction.md）。这里负责：
- 把中文名（含俗称）解析成游戏键；
- 校验：名字都能解析、字段取值合法、每一步的原文引用确实出现在攻略原文里（防止抽取时编造）；
- 和 OP.GG 统计出的阵容卡片对应起来（同一主 C、核心棋子重合最多的那张）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .data import DATA_ROOT, SetData, load_set

STYLES = {"reroll": "追三星", "fast8": "速 8", "fast9": "速 9", "fast10": "速 10"}
ACTIONS = {
    "level": "升级",
    "roll": "大 D",
    "slow_roll": "慢 D",
    "save": "存钱",
    "no_roll": "不 D 牌",
}
PHASES = {"early": "前期", "mid": "中期", "late": "后期"}
STREAKS = {"win": "连胜", "lose": "连败", "any": "不强求"}
STAGE = re.compile(r"^[1-7](-[1-7])?$")


class PlaybookError(ValueError):
    pass


@dataclass(frozen=True)
class StarGoal:
    unit: str  # 棋子键
    star: int

    def text(self, sd: SetData) -> str:
        return f"{sd.champions[self.unit].display}{self.star}星"


@dataclass
class Step:
    phase: str
    do: str
    quote: str
    at: str | None = None  # "3-2" 或 "4"（整个阶段）
    level: int | None = None  # None 表示"继续升级"或不限等级
    until: list[StarGoal] = field(default_factory=list)  # D 到这些星级为止
    any: bool = False  # until/after 满足其一即可
    after: list[StarGoal] = field(default_factory=list)  # 前提：这些星级已经达成
    keep_gold: int | None = None  # 慢 D 时保留的金币
    board_star: int | None = None  # D 到场上全员几星
    rolls: int | None = None  # 固定刷新次数（如解锁任务）
    by: str | None = None  # 最迟在哪个回合前完成
    condition: str | None = None  # 只能用文字表达的前提

    def describe(self, sd: SetData) -> str:
        parts = []
        if self.at:
            parts.append(self.at if "-" in self.at else f"{self.at} 阶段")
        if self.after:
            joiner = "或" if self.any and not self.until else "、"
            parts.append(joiner.join(g.text(sd) for g in self.after) + " 之后")
        verb = ACTIONS[self.do]
        if self.do == "level":
            parts.append(f"升到 {self.level} 级" if self.level else "继续升人口")
        else:
            parts.append(f"{self.level} 级{verb}" if self.level else verb)
        if self.rolls:
            parts.append(f"{self.rolls} 次")
        if self.keep_gold is not None:
            parts.append(f"保留 {self.keep_gold} 金币")
        if self.until:
            joiner = "或" if self.any else "、"
            parts.append("直到 " + joiner.join(g.text(sd) for g in self.until))
        if self.board_star:
            parts.append(f"直到全员 {self.board_star} 星")
        if self.by:
            parts.append(f"（{self.by} 之前）")
        s = "，".join(parts)
        if self.condition:
            s += f"［条件：{self.condition}］"
        return s


@dataclass
class Playbook:
    source_id: int
    name: str
    style: str
    roll_level: int | None
    carry: str
    core: list[StarGoal]
    core_any: bool
    open: dict
    early: dict
    steps: list[Step]
    unlocks: list[dict]
    late_adds: list[str]
    notes: list[str]
    tier: str | None = None
    tags: list[str] = field(default_factory=list)
    source_text: dict = field(default_factory=dict)

    @property
    def style_text(self) -> str:
        if self.style == "reroll" and self.roll_level:
            return f"{self.roll_level} 级追三星"
        return STYLES[self.style]

    def phase_steps(self, phase: str) -> list[Step]:
        return [s for s in self.steps if s.phase == phase]


# ---------- 解析 ----------
def _goal(sd: SetData, s: str, where: str) -> StarGoal:
    m = re.match(r"^(.+):([1-4])$", s)
    if not m:
        raise PlaybookError(f"{where}：星级目标要写成 名字:星级，实际是 {s!r}")
    try:
        key = sd.champion(m.group(1)).key
    except KeyError as e:
        raise PlaybookError(f"{where}：{e.args[0]}") from None
    return StarGoal(key, int(m.group(2)))


def _unit(sd: SetData, name: str, where: str) -> str:
    try:
        return sd.champion(name.split(":")[0]).key
    except KeyError as e:
        raise PlaybookError(f"{where}：{e.args[0]}") from None


def _trait(sd: SetData, s: str, where: str) -> dict:
    name, _, count = s.partition(":")
    key = sd.trait_key(name)
    if key is None:
        raise PlaybookError(f"{where}：找不到羁绊 {name}")
    return {"key": key, "count": int(count) if count else None}


def _item(sd: SetData, name: str, where: str) -> str:
    key = sd.item_key(name)
    if key is None:
        raise PlaybookError(f"{where}：找不到装备 {name}")
    return key


def _augment(sd: SetData, name: str, where: str) -> str:
    hits = [k for k, a in sd.augments.items() if a.get("name_zh") == name]
    if len(hits) != 1:
        raise PlaybookError(f"{where}：海克斯 {name} 匹配到 {len(hits)} 个")
    return hits[0]


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _check_quote(quote: str, source: str, where: str) -> None:
    if not quote:
        raise PlaybookError(f"{where}：缺少原文引用")
    if _norm_text(quote) not in source:
        raise PlaybookError(f"{where}：引用不在攻略原文里：{quote}")


def _source_text(guide: dict) -> str:
    t = guide["text"]
    tips = "".join(tip.get("description", "") for tip in t.get("tips") or [])
    return _norm_text("".join(t[k] for k in ("core", "open", "early", "mid", "final")) + tips)


_ROLL_LEVEL_TAG = re.compile(r"^(\d)(?:/\d)?级追三星$")
STEP_FIELDS = {"phase", "do", "quote", "at", "level", "until", "any", "after", "keep_gold", "board_star", "rolls", "by", "condition"}


def parse_playbook(sd: SetData, raw: dict, guide: dict) -> Playbook:
    where = f"剧本 {raw.get('source_id')} {raw.get('name')}"
    source = _source_text(guide)
    max_level = 11

    style = raw["style"]
    if style not in STYLES:
        raise PlaybookError(f"{where}：未知打法 {style}")
    roll_level = raw.get("roll_level")
    if style == "reroll":
        if roll_level is None:
            raise PlaybookError(f"{where}：追三星阵容要写 roll_level")
        # 和 datatft 的标签核对（例如"4/5级追三星"→ 4 或 5）
        for tag in guide.get("tags") or []:
            m = _ROLL_LEVEL_TAG.match(tag)
            if m and not int(m.group(1)) <= roll_level <= int(m.group(1)) + 1:
                raise PlaybookError(f"{where}：roll_level={roll_level} 和标签 {tag} 不符")

    op = dict(raw.get("open") or {})
    _check_quote(op.get("quote", ""), source, f"{where} 开启条件")
    open_ = {
        "units": [_unit(sd, u, f"{where} 开启条件") for u in op.get("units", [])],
        "unit_stars": {_unit(sd, u, where): int(u.split(":")[1]) for u in op.get("units", []) if ":" in u},
        "traits": [_trait(sd, t, f"{where} 开启条件") for t in op.get("traits", [])],
        "items": [_item(sd, i, f"{where} 开启条件") for i in op.get("items", [])],
        "augments": [_augment(sd, a, f"{where} 开启条件") for a in op.get("augments", [])],
        "hero_augment_required": bool(op.get("hero_augment_required")),
        "item_type": op.get("item_type"),
        "econ_augment": bool(op.get("econ_augment")),
        "quote": op["quote"],
    }
    if open_["item_type"] not in (None, "AD", "AP"):
        raise PlaybookError(f"{where}：item_type 只能是 AD/AP")
    if open_["hero_augment_required"] and not open_["augments"]:
        raise PlaybookError(f"{where}：要求专属海克斯但没写是哪个")

    ea = dict(raw.get("early") or {})
    _check_quote(ea.get("quote", ""), source, f"{where} 前期")
    if ea.get("streak") not in STREAKS:
        raise PlaybookError(f"{where}：streak 只能是 {list(STREAKS)}")
    early = {
        "streak": ea["streak"],
        "traits": [_trait(sd, t, f"{where} 前期") for t in ea.get("traits", [])],
        "carousel": [_item(sd, i, f"{where} 选秀") for i in ea.get("carousel", [])],
        "quote": ea["quote"],
    }

    steps = []
    for i, s in enumerate(raw.get("steps", []), start=1):
        w = f"{where} 第 {i} 步"
        extra = set(s) - STEP_FIELDS
        if extra:
            raise PlaybookError(f"{w}：未知字段 {sorted(extra)}")
        if s.get("phase") not in PHASES:
            raise PlaybookError(f"{w}：phase 只能是 {list(PHASES)}")
        if s.get("do") not in ACTIONS:
            raise PlaybookError(f"{w}：do 只能是 {list(ACTIONS)}")
        for k in ("at", "by"):
            if s.get(k) is not None and not STAGE.match(s[k]):
                raise PlaybookError(f"{w}：{k} 要写成 3-2 或 4，实际是 {s[k]!r}")
        lv = s.get("level")
        if lv is not None and not 1 <= lv <= max_level:
            raise PlaybookError(f"{w}：等级 {lv} 不合法")
        _check_quote(s.get("quote", ""), source, w)
        step = Step(
            phase=s["phase"],
            do=s["do"],
            quote=s["quote"],
            at=s.get("at"),
            level=lv,
            until=[_goal(sd, g, w) for g in s.get("until", [])],
            any=bool(s.get("any")),
            after=[_goal(sd, g, w) for g in s.get("after", [])],
            keep_gold=s.get("keep_gold"),
            board_star=s.get("board_star"),
            rolls=s.get("rolls"),
            by=s.get("by"),
            condition=s.get("condition"),
        )
        if step.do in ("roll", "slow_roll") and not (step.until or step.board_star or step.rolls or step.condition):
            # 没有停止条件的 D 牌（如"拉8D牌"）也允许，但必须在 8 级以上的速升阵容里
            if not (style != "reroll" and step.level and step.level >= 8):
                raise PlaybookError(f"{w}：D 牌步骤没有停止条件")
        steps.append(step)

    unlocks = []
    for u in raw.get("unlocks", []):
        _check_quote(u.get("quote", ""), source, f"{where} 解锁 {u.get('unit')}")
        unlocks.append({"unit": _unit(sd, u["unit"], where), "how": u["how"], "quote": u["quote"]})
        if not sd.champions[unlocks[-1]["unit"]].unlockable:
            raise PlaybookError(f"{where}：{u['unit']} 不是解锁棋子")

    return Playbook(
        source_id=raw["source_id"],
        name=raw["name"],
        style=style,
        roll_level=roll_level,
        carry=_unit(sd, raw["carry"], where),
        core=[_goal(sd, g, where) for g in raw["core"]],
        core_any=bool(raw.get("core_any")),
        open=open_,
        early=early,
        steps=steps,
        unlocks=unlocks,
        late_adds=[_unit(sd, u, f"{where} 后期补充") for u in raw.get("late_adds", [])],
        notes=list(raw.get("notes", [])),
        tier=guide.get("tier"),
        tags=list(guide.get("tags") or []),
        source_text=guide["text"],
    )


@dataclass
class Playbooks:
    sd: SetData
    meta: dict
    items: list[Playbook]

    def find(self, query: str) -> Playbook:
        q = query.strip()
        for p in self.items:
            if str(p.source_id) == q or p.name == q:
                return p
        hits = [p for p in self.items if q in p.name]
        if not hits:
            try:
                key = self.sd.champion(q).key
                hits = [p for p in self.items if p.carry == key]
            except KeyError:
                pass
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise KeyError(f"找不到剧本：{query}")
        raise KeyError(f"剧本 {query} 有多个匹配：" + "、".join(f"{p.name}（{p.source_id}）" for p in hits))

    def for_carry(self, unit_key: str) -> list[Playbook]:
        return [p for p in self.items if p.carry == unit_key or any(g.unit == unit_key for g in p.core)]


@lru_cache(maxsize=None)
def load_playbooks(set_number: int = 19, root: Path | None = None) -> Playbooks:
    sd = load_set(set_number, root)
    d = (root or DATA_ROOT) / f"s{set_number}" / "guides"
    guides = {g["id"]: g for g in json.loads((d / "datatft.json").read_text(encoding="utf-8"))["guides"]}
    raw = json.loads((d / "playbooks.json").read_text(encoding="utf-8"))
    items = []
    seen = set()
    for p in raw["playbooks"]:
        if p["source_id"] not in guides:
            raise PlaybookError(f"剧本 {p['source_id']} 找不到对应的攻略原文")
        if p["source_id"] in seen:
            raise PlaybookError(f"剧本 {p['source_id']} 重复")
        seen.add(p["source_id"])
        items.append(parse_playbook(sd, p, guides[p["source_id"]]))
    return Playbooks(sd=sd, meta=raw["meta"], items=items)


# ---------- 和 OP.GG 阵容卡片对应 ----------
def match_comp(pb: Playbook, comps: list) -> tuple[object | None, float]:
    """找对应的 OP.GG 阵容卡片，返回 (卡片, 核心棋子重合度 0–1)；找不到返回 (None, 0)。

    要求打法一致（追三星对追三星、运营对运营），并且主 C 相同，或者剧本的核心棋子
    至少三分之二是卡片的核心棋子。多张符合时依次比较：重合度、卡片名里的羁绊是否出现在剧本名里
    （区分"爵士乐 金克丝"和"离子火花 金克丝"）、主 C 是否相同、对局数。
    """
    want = {g.unit for g in pb.core} | {pb.carry}
    best, best_key = None, None
    for c in comps:
        if c.is_reroll != (pb.style == "reroll"):
            continue
        core = {u.key for u in c.core_units}
        same_carry = c.carry is not None and c.carry.key == pb.carry
        overlap = len(want & core) / len(want)
        if not same_carry and overlap < 2 / 3:
            continue
        name_hint = c.name.split()[0] in pb.name
        key = (round(overlap, 2), name_hint, same_carry, c.games)
        if best_key is None or key > best_key:
            best, best_key = c, key
    return (best, best_key[0]) if best else (None, 0.0)
