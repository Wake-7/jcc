import dataclasses
import importlib.util
from pathlib import Path

from jcc.engine.turn import TurnPlan, _decide_items
from jcc.engine.target import evaluate
from jcc.knowledge import load_knowledge
from jcc.playbook import load_playbooks
from jcc.state import GameState

spec = importlib.util.spec_from_file_location("riot_stats", Path(__file__).parent.parent / "tools" / "riot_stats.py")
riot_stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(riot_stats)


def _player(placement, units, level=8):
    return {"placement": placement, "level": level, "traits": [["DA_Renegade19", 3, 1]], "units": units}


def test_aggregate_placements_and_deltas():
    # 两场：带无尽之刃的金克丝都拿第 1，不带的都拿第 8
    m = [
        {"id": f"KR_{i}", "datetime": 1796400000000, "players": [
            _player(1, [["DA_Jinx19", 2, ["DA_InfinityEdge"]]], level=9),
            _player(8, [["DA_Jinx19", 1, []]]),
        ]}
        for i in range(2)
    ]
    s = riot_stats.aggregate(m, min_n=1)
    assert s["matches"] == 2 and s["players"] == 4
    assert s["units"]["DA_Jinx19"]["avg"] == 4.5
    assert s["units"]["DA_Jinx19"]["stars"]["2"]["avg"] == 1.0
    ie = s["unit_items"]["DA_Jinx19"]["DA_InfinityEdge"]
    assert ie["n"] == 2 and ie["avg"] == 1.0 and ie["delta"] == -3.5
    assert s["levels"]["9"]["dist"][0] == 1.0
    assert s["traits"]["DA_Renegade19:1"]["n"] == 4


def test_item_fallback_uses_riot_stats():
    kn = load_knowledge(19)
    st = GameState.load("examples/state_2-1.json", kn.sd)
    opt = next(o for o in evaluate(kn, load_playbooks(19), st) if o.excluded is None)
    carry = opt.goals[0].key
    card = dataclasses.replace(opt.card, guide={**opt.card.guide, "item_priority": []})
    riot = {"unit_items": {carry: {"DA_InfinityEdge": {"n": 200, "avg": 3.0, "top4": 0.7, "delta": -1.0}}}, "items": {}}
    kn2 = dataclasses.replace(kn, riot=riot)
    st2 = dataclasses.replace(st, item_components=["DA_Component_BFSword", "DA_Component_SparringGloves"])
    plan = TurnPlan(dataclasses.replace(opt, card=card))
    _decide_items(kn.sd, kn2, st2, plan.option, plan)
    items = [a for a in plan.actions if a.kind == "item"]
    assert items and "Riot" in items[0].detail
    assert kn2.unit_item_stats(carry)[0][2] < -0.7  # 200 / 250 收缩


def test_riot_comp_blend_adjustment():
    kn = load_knowledge(19)
    st = GameState.load("examples/state_3-2.json", kn.sd)
    card = kn.comp("护卫 烈娜塔·戈拉斯克")
    fake = dataclasses.replace(kn, riot_comps={card.id: {"n": 300, "riot_avg": card.avg_placement + 1.0,
                                                          "opgg_avg": card.avg_placement}})
    opt = next(o for o in evaluate(fake, load_playbooks(19), st) if o.card is card)
    adj = dict((k.split("（")[0], v) for k, v in opt.adjustments)
    assert abs(adj["Riot 排位实测平均名次 " + f"{card.avg_placement + 1.0:.2f}"] - 0.25) < 1e-9  # 0.5 × 1.0 × 300/600


def test_riot_reach_blend_penalizes_lower_observed_reach():
    # Riot 实测成型率比 OP.GG 低、成型/没成型名次一样：预期名次应变差（修正为正）
    from jcc.engine.target import _riot_correction

    kn = load_knowledge(19)
    st = GameState.load("examples/state_3-2.json", kn.sd)
    opt = next(o for o in evaluate(dataclasses.replace(kn, riot_comps={}), load_playbooks(19), st)
               if o.excluded is None and 0 < o.p_reach < 1)
    perf = opt.card.guide.get("performance") or {}
    hit = perf.get("reached_avg_placement") or opt.card.avg_placement - 0.4
    miss = perf.get("stalled_avg_placement") or opt.card.avg_placement + 0.8
    rc = {"n": 300, "riot_avg": 4.5, "opgg_avg": 4.5, "opgg_reach": 0.9, "riot_reach": 0.45,
          "riot_reached_avg": hit, "riot_stalled_avg": miss}
    shift, label = _riot_correction(opt, rc, hit, miss)
    assert shift > 0 and "成型率 45%" in label
    # w = 0.5 × 300/600 = 0.25 → 成型率按 (0.75×0.9 + 0.25×0.45)/0.9 = 0.875 缩放
    p = opt.p_reach * 0.875
    assert abs(shift - ((p * hit + (1 - p) * miss) - opt.base)) < 1e-9
