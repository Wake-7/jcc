"""验证题库：真实局面 + 专家答案，检查引擎建议和专家是否一致，并用来校准经验参数。

题目放在 validation/cases/*.json，一题一个文件：

    {
      "id": "4-1-阿萝拉-升8",
      "source": "谁给的答案、局面出处",
      "state": {...局面，格式同 examples/state_*.json...},   # 或 "state_file": "examples/state_4-1.json"
      "augment_choices": ["A", "B", "C"],                      # 可选：本回合海克斯三选一
      "expect": {
        "comp": ["阿萝拉"],         # 目标阵容名里包含其中任意一个
        "carry": "阿萝拉",           # 主 C（第一个成型目标）
        "augment": "救生员值班中",   # 海克斯选哪个
        "level": true,               # 这回合要不要升级
        "roll": "no",                # no（不 D）/ yes（D）/ all_in（D 到 0–10 金币）/ slow（D 但保留 ≥ 20 金币）
        "buy": ["阿萝拉"], "not_buy": [], "sell": ["卡特琳娜"], "not_sell": ["阿萝拉"],
        "item": ["无尽之刃"]         # 建议合的装备里包含
      },
      "weight": 1
    }

expect 里只写专家确定的项，没写的不检查。

    python -m jcc validate
    python -m jcc validate --sweep target.SWITCH_COST=0.4,0.8,1.2 --sweep GRADE_WEIGHT=0.05,0.1,0.2
"""

from __future__ import annotations

import importlib
import itertools
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .data import SetData, load_set
from .state import GameState

CASES_DIR = Path(__file__).resolve().parent.parent / "validation" / "cases"


@dataclass
class Check:
    name: str
    ok: bool
    want: object
    got: object


@dataclass
class CaseResult:
    id: str
    weight: float
    checks: list[Check] = field(default_factory=list)
    error: str | None = None

    @property
    def passed(self) -> int:
        return sum(c.ok for c in self.checks)


def load_cases(root: Path = CASES_DIR) -> list[dict]:
    cases = []
    for p in sorted(root.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        d.setdefault("id", p.stem)
        d["_path"] = str(p)
        cases.append(d)
    return cases


def _state(case: dict, sd: SetData) -> GameState:
    if "state" in case:
        return GameState.from_dict(case["state"], sd)
    path = Path(case["state_file"])
    if not path.is_absolute():
        path = CASES_DIR.parent.parent / path
    return GameState.load(path, sd)


def _names(sd: SetData, names: list[str]) -> list[str]:
    return [sd.champion(n).display for n in names]


def _roll_kind(plan) -> tuple[str, int | None]:
    for a in plan.actions:
        if a.kind == "roll":
            m = re.search(r"保留 (\d+)|到 (\d+) 金币", a.text)
            stop = int(next(g for g in m.groups() if g)) if m else None
            return "yes", stop
    return "no", None


def run_case(case: dict, sd: SetData | None = None) -> CaseResult:
    from .engine import advise

    sd = sd or load_set(case.get("state", {}).get("set", 19))
    res = CaseResult(case["id"], float(case.get("weight", 1)))
    try:
        state = _state(case, sd)
        _, plan = advise(state, case.get("augment_choices"))
    except Exception as e:  # 题目写错（名字不认识等）时报告，不中断整套题
        res.error = f"{type(e).__name__}: {e}"
        return res
    exp = case.get("expect", {})
    acts = plan.actions

    def texts(kind):
        return [a.text for a in acts if a.kind == kind]

    def add(name, ok, want, got):
        res.checks.append(Check(name, bool(ok), want, got))

    if "comp" in exp:
        add("阵容", any(c in plan.option.name for c in exp["comp"]), exp["comp"], plan.option.name)
    if "carry" in exp:
        got = sd.champions[plan.option.goals[0].key].display if plan.option.goals else None
        add("主 C", got == sd.champion(exp["carry"]).display, exp["carry"], got)
    if "augment" in exp:
        got = next((t for t in texts("augment")), None)
        add("海克斯", got is not None and exp["augment"] in got, exp["augment"], got)
    if "level" in exp:
        got = bool(texts("level"))
        add("升级", got == exp["level"], "升" if exp["level"] else "不升", texts("level") or "不升")
    if "roll" in exp:
        kind, stop = _roll_kind(plan)
        want = exp["roll"]
        if want == "all_in":
            ok = kind == "yes" and stop is not None and stop <= 10
        elif want == "slow":
            ok = kind == "yes" and stop is not None and stop >= 20
        else:
            ok = kind == want
        add("D 牌", ok, want, f"D，保留 {stop}" if kind == "yes" else "不 D")
    for key, kind, neg in (("buy", "buy", False), ("not_buy", "buy", True), ("sell", "sell", False), ("not_sell", "sell", True)):
        for n in _names(sd, exp.get(key, [])):
            hit = any(n in t for t in texts(kind))
            verb = ("不" if neg else "要") + ("买" if kind == "buy" else "卖")
            add(f"{verb} {n}", hit != neg, verb, texts(kind) or "无")
    for it in exp.get("item", []):
        name = sd.items.get(sd.item_key(it) or it, {}).get("name_zh") or it
        add("合 " + name, any(name in t for t in texts("item")), "要合", texts("item") or "无")
    return res


def score(results: list[CaseResult]) -> float:
    """加权通过率：每题按通过的检查项比例计分。题目出错算 0 分。"""
    total = sum(r.weight for r in results)
    got = sum(r.weight * (r.passed / len(r.checks) if r.checks else 0.0) for r in results)
    return got / total if total else 0.0


def run_all(cases: list[dict]) -> list[CaseResult]:
    return [run_case(c) for c in cases]


# ---------- 参数扫描 ----------
PARAM_MODULES = ("jcc.engine", "jcc.engine.target", "jcc.engine.turn", "jcc.engine.common")


def _param(name: str):
    """"SWITCH_COST" 或 "target.SWITCH_COST" → (模块, 名字)。"""
    if "." in name:
        mod, attr = name.rsplit(".", 1)
        mods = [importlib.import_module(mod if mod.startswith("jcc") else f"jcc.engine.{mod}")]
    else:
        attr, mods = name, [importlib.import_module(m) for m in PARAM_MODULES]
    for m in mods:
        if isinstance(getattr(m, attr, None), (int, float)):
            return m, attr
    raise KeyError(f"找不到数值参数：{name}")


def sweep(cases: list[dict], grid: dict[str, list[float]]) -> list[tuple[dict, float]]:
    targets = {name: _param(name) for name in grid}
    original = {name: getattr(m, a) for name, (m, a) in targets.items()}
    out = []
    try:
        for values in itertools.product(*grid.values()):
            combo = dict(zip(grid, values))
            for name, v in combo.items():
                m, a = targets[name]
                setattr(m, a, v)
            out.append((combo, score(run_all(cases))))
    finally:
        for name, v in original.items():
            m, a = targets[name]
            setattr(m, a, v)
    return sorted(out, key=lambda x: -x[1])
