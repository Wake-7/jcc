"""生成验证题库的题目草稿：专家只需核对局面、填答案。

用法：
    python tools/make_case_drafts.py --n 40 --out validation/drafts

局面按 OP.GG 阵容时间线生成：随机选一套阵容（按样本数加权）和一个关键回合（2-1 / 3-2 / 4-1 / 4-2 / 5-1 等），
场上棋子按该回合这套阵容玩家的常见棋子和星级抽样，金币、血量、连胜连败、商店、散件、海克斯按阶段随机。
2-1、3-2、4-2 回合附带海克斯三选一。

草稿的 expect 是空的。专家把局面改到符合实战（不合理的地方直接改），填好 expect，再移到 validation/cases/。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jcc.engine.common import stage_index  # noqa: E402
from jcc.knowledge import load_knowledge  # noqa: E402

# 关键回合多抽一些：2-1（第一个海克斯）、3-2（定阵容）、4-1 / 4-2（升 8 大 D）、5-1（速 9）
STAGES = {"2-1": 3, "2-5": 1, "3-2": 3, "3-5": 1, "4-1": 3, "4-2": 3, "5-1": 2, "5-5": 1, "6-1": 1}
AUGMENT_ROUNDS = {"2-1", "3-2", "4-2"}
GOLD = {2: (4, 30), 3: (15, 55), 4: (10, 70), 5: (10, 80), 6: (5, 90)}
HP = {2: (75, 100), 3: (50, 92), 4: (25, 80), 5: (12, 65), 6: (8, 50)}
COMPONENTS = ["暴风大剑", "锁子甲", "巨人腰带", "无用大棒", "负极斗篷", "反曲之弓", "拳套", "女神之泪"]


def _timeline_at(card, stage: str):
    """时间线里在该回合时已经到达的最高等级那一项（时间线每项是该等级结束时的状态）。"""
    now = stage_index(stage)
    best = None
    for t in card.timeline:
        if t.get("stage") and stage_index(t["stage"]) <= now + 3:
            if best is None or t["level"] > best["level"]:
                best = t
    return best


def draft(kn, rng: random.Random, i: int, stage: str | None = None) -> dict | None:
    sd = kn.sd
    cards = [c for c in kn.comps if c.timeline and c.games >= 1000]
    card = rng.choices(cards, weights=[c.games for c in cards])[0]
    stage = stage or rng.choices(list(STAGES), weights=list(STAGES.values()))[0]
    t = _timeline_at(card, stage)
    if t is None:
        return None
    level = t["level"]
    # 按出场率抽样，再用出场率最高的补满到等级数（场上人口）
    units = [u for u in t["units"] if rng.random() < u["rate"]][:level]
    for u in sorted(t["units"], key=lambda u: -u["rate"]):
        if len(units) >= level:
            break
        if u not in units:
            units.append(u)
    if len(units) < min(level, 3):
        return None
    board = [{"unit": sd.champions[u["key"]].display, "star": u["star"]} for u in units]
    bench = []
    for u in rng.sample(units, k=min(len(units), rng.randint(0, 2))):
        bench.append({"unit": sd.champions[u["key"]].display, "star": 1})
    big = int(stage[0])
    if big >= 4 and card.carry:
        for b in board:
            if sd.champion(b["unit"]).key == card.carry.key:
                b["items"] = [sd.items[k]["name_zh"] for k in card.carry.items[: rng.randint(1, 3)] if k in sd.items]
    odds = sd.shop_odds(min(level, 10))
    pool = [c for c in sd.shop_champions() if 1 <= c.cost <= 5]
    shop = []
    for _ in range(5):
        cost = rng.choices([1, 2, 3, 4, 5], weights=odds)[0]
        shop.append(rng.choice([c for c in pool if c.cost == cost]).display)
    graded = [a for a in kn.augments.values() if a.grade in ("OP", "S", "A", "B")]
    n_aug = sum(stage_index(stage) > stage_index(s) for s in AUGMENT_ROUNDS)
    augments = [a.name_zh for a in rng.sample(graded, n_aug)]
    d = {
        "id": f"draft_{i:02d}_{stage}",
        "source": f"草稿（tools/make_case_drafts.py 按 OP.GG【{card.name}】{stage} 的常见棋子随机生成）："
                  "请按实战修改局面，填写 expect 后移到 validation/cases/",
        "state": {
            "set": sd.set_number,
            "stage": stage,
            "level": level,
            "xp": rng.randint(0, 10),
            "gold": rng.randint(*GOLD[big]),
            "hp": rng.randint(*HP[big]),
            "streak": rng.choice([-4, -3, -2, 0, 0, 0, 2, 3, 4]),
            "board": board,
            "bench": bench,
            "shop": shop,
            "augments": augments,
            "item_components": rng.sample(COMPONENTS, rng.randint(0, 3)),
        },
        "expect": {},
    }
    if stage in AUGMENT_ROUNDS:
        d["augment_choices"] = [a.name_zh for a in rng.sample([a for a in graded if a.name_zh not in augments], 3)]
    return d


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", type=int, default=19)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=19)
    ap.add_argument("--out", type=Path, default=Path("validation/drafts"))
    args = ap.parse_args()
    kn = load_knowledge(args.set)
    rng = random.Random(args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    # 回合按权重分层分配（不靠随机），保证各关键回合都有题
    total = sum(STAGES.values())
    plan = [st for st, w in STAGES.items() for _ in range(max(1, round(args.n * w / total)))]
    plan = (plan * (args.n // len(plan) + 1))[: args.n]
    made = 0
    while made < args.n:
        d = draft(kn, rng, made + 1, plan[made])
        if d is None:
            continue
        made += 1
        (args.out / f"{d['id']}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{made} 道草稿 → {args.out}")


if __name__ == "__main__":
    main()
