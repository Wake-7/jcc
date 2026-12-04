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

对照组（例如直接问大模型）：`python -m jcc validate --prompt 题号` 生成提问文本，把对方的回答按下面的格式记在
题目的 "baselines" 里，评分时和引擎用同一套检查：

    "baselines": {"llm": {"comp": "法师 阿萝拉", "carry": "阿萝拉", "augment": "…", "level": true,
                          "roll": "no", "keep_gold": 50, "buy": ["阿萝拉"], "sell": ["卡特琳娜"], "item": ["无尽之刃"]}}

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


def _roll_kind(plan) -> tuple[str, int | None]:
    for a in plan.actions:
        if a.kind == "roll":
            m = re.search(r"保留 (\d+)|到 (\d+) 金币", a.text)
            stop = int(next(g for g in m.groups() if g)) if m else None
            return "yes", stop
    return "no", None


def plan_answer(sd: SetData, plan) -> dict:
    """把引擎的本回合计划转成和对照组相同的答案格式。"""
    acts = plan.actions
    kind, stop = _roll_kind(plan)
    aug = next((a.text for a in acts if a.kind == "augment"), None)
    return {
        "comp": plan.option.name,
        "carry": sd.champions[plan.option.goals[0].key].display if plan.option.goals else None,
        "augment": aug,
        "level": any(a.kind == "level" for a in acts),
        "roll": kind,
        "keep_gold": stop,
        "buy": [a.text for a in acts if a.kind == "buy"],
        "sell": [a.text for a in acts if a.kind == "sell"],
        "item": [a.text for a in acts if a.kind == "item"],
    }


def compare(sd: SetData, exp: dict, ans: dict) -> list[Check]:
    """逐项比较专家答案 exp 和某个回答 ans（引擎或对照组）。ans 里的买卖、装备可以是名字或整句。"""
    checks: list[Check] = []

    def add(name, ok, want, got):
        checks.append(Check(name, bool(ok), want, got))

    def contains(lst, name):
        return any(name in t for t in (lst or []))

    if "comp" in exp:
        got = ans.get("comp") or ""
        add("阵容", any(c in got for c in exp["comp"]), exp["comp"], got or "无")
    if "carry" in exp:
        got = ans.get("carry")
        try:
            got = sd.champion(got).display if got else None
        except KeyError:
            pass
        add("主 C", got == sd.champion(exp["carry"]).display, exp["carry"], got)
    if "augment" in exp:
        got = ans.get("augment")
        add("海克斯", bool(got) and exp["augment"] in got, exp["augment"], got)
    if "level" in exp:
        got = ans.get("level")
        add("升级", got == exp["level"], "升" if exp["level"] else "不升", "升" if got else "不升")
    if "roll" in exp:
        kind = "no" if ans.get("roll") in (None, "no", False) else "yes"
        stop = ans.get("keep_gold")
        if ans.get("roll") == "all_in" and stop is None:
            stop = 0
        if ans.get("roll") == "slow" and stop is None:
            stop = 50
        want = exp["roll"]
        if want == "all_in":
            ok = kind == "yes" and stop is not None and stop <= 10
        elif want == "slow":
            ok = kind == "yes" and stop is not None and stop >= 20
        else:
            ok = kind == want
        add("D 牌", ok, want, f"D，保留 {stop}" if kind == "yes" else "不 D")

    def display(n):
        try:
            return sd.champion(n).display
        except KeyError:
            return n

    for key, field_, neg in (("buy", "buy", False), ("not_buy", "buy", True), ("sell", "sell", False), ("not_sell", "sell", True)):
        lst = [display(x) for x in ans.get(field_) or []]
        for n in exp.get(key, []):
            n = display(n)
            verb = ("不" if neg else "要") + ("买" if field_ == "buy" else "卖")
            add(f"{verb} {n}", contains(lst, n) != neg, verb, lst or "无")
    for it in exp.get("item", []):
        name = sd.items.get(sd.item_key(it) or it, {}).get("name_zh") or it
        lst = [sd.items.get(sd.item_key(x) or x, {}).get("name_zh") or x for x in ans.get("item") or []]
        add("合 " + name, contains(lst, name), "要合", lst or "无")
    return checks


def _sd(case: dict) -> SetData:
    return load_set(case.get("state", {}).get("set", 19))


def run_case(case: dict, sd: SetData | None = None) -> CaseResult:
    from .engine import advise

    sd = sd or _sd(case)
    res = CaseResult(case["id"], float(case.get("weight", 1)))
    try:
        state = _state(case, sd)
        _, plan = advise(state, case.get("augment_choices"))
    except Exception as e:  # 题目写错（名字不认识等）时报告，不中断整套题
        res.error = f"{type(e).__name__}: {e}"
        return res
    res.checks = compare(sd, case.get("expect", {}), plan_answer(sd, plan))
    return res


def run_baselines(cases: list[dict]) -> dict[str, list[CaseResult]]:
    """对照组的回答（题目里的 baselines）逐题评分；没回答的题算 0 分。"""
    names = sorted({n for c in cases for n in c.get("baselines", {})})
    out: dict[str, list[CaseResult]] = {}
    for name in names:
        rs = []
        for c in cases:
            sd = _sd(c)
            r = CaseResult(c["id"], float(c.get("weight", 1)))
            ans = c.get("baselines", {}).get(name)
            if ans is None:
                r.error = "没有回答"
            else:
                r.checks = compare(sd, c.get("expect", {}), ans)
            rs.append(r)
        out[name] = rs
    return out


def prompt(case: dict) -> str:
    """把局面写成给大模型的提问（中文），要求按对照组的 JSON 格式回答。"""
    sd = _sd(case)
    st = _state(case, sd)

    def units(us):
        return "、".join(f"{sd.champions[u.key].display}{u.star}星" + (f"（{'、'.join(u.items)}）" if u.items else "") for u in us) or "无"

    lines = [
        f"金铲铲之战 S{sd.set_number}（版本 {sd.version}）排位，现在是 {st.stage} 回合。",
        f"等级 {st.level}（经验 {st.xp}），金币 {st.gold}，血量 {st.hp}，连胜/连败 {st.streak}。",
        f"场上：{units(st.board)}",
        f"备战席：{units(st.bench)}",
        "商店：" + ("、".join(sd.champions[k].display if k else "空" for k in st.shop) or "无"),
        "已有海克斯：" + ("、".join(st.augments) or "无"),
        "散件：" + ("、".join(st.item_components) or "无"),
    ]
    if st.unlocked:
        lines.append("已解锁：" + "、".join(sd.champions[k].display for k in st.unlocked))
    choices = case.get("augment_choices") or st.augment_choices
    if choices:
        lines.append("本回合海克斯三选一：" + "、".join(choices))
    for o in st.opponents:
        lines.append(f"对手 {o.name}：{units(o.units)}")
    lines += [
        "",
        "请决定这一回合怎么打：目标阵容、主 C、" + ("选哪个海克斯、" if choices else "") + "升不升级、D 不 D（D 的话保留多少金币）、"
        "买哪些牌、卖哪些牌、合什么装备。只输出一个 JSON，格式：",
        '{"comp": "阵容名", "carry": "主C", "augment": "海克斯或null", "level": true/false, '
        '"roll": "no/yes", "keep_gold": 数字或null, "buy": ["棋子"], "sell": ["棋子"], "item": ["装备"]}',
    ]
    return "\n".join(lines)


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
