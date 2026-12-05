import dataclasses

from jcc.data import load_set
from jcc.engine import advise
from jcc.engine.common import poisson_at_least, project_gold, stage_index, stage_name
from jcc.state import GameState

SD = load_set(19)


def load(name):
    return GameState.load(f"examples/state_{name}.json", SD)


def test_stage_index_roundtrip():
    assert stage_index("1-1") == 0
    assert stage_index("2-1") == 4
    assert stage_index("3-2") == 12
    assert stage_index("4") == stage_index("4-1")
    for i in range(40):
        assert stage_index(stage_name(i)) == i


def test_project_gold_and_poisson():
    g, rounds = project_gold(SD, 50, "3-2", "3-5", 0)
    assert rounds == 3 and g == 50 + 3 * (5 + 5)
    assert poisson_at_least(0, 0) == 1.0
    assert abs(poisson_at_least(1, 1.0) - (1 - 2.718281828 ** -1)) < 1e-6


def test_augment_choice_uses_resulting_comp():
    # 2-1 手里有二星雷克顿和两张艾希，三选一里有雷克顿专属海克斯：应该拿它并走雷克顿
    options, plan = advise(load("2-1"))
    aug = [a for a in plan.actions if a.kind == "augment"]
    assert aug and "救生员值班中" in aug[0].text
    assert plan.option.goals[0].key == "DA_Renekton19"
    assert plan.option.playbook is not None and plan.option.playbook.source_id == 16355


def test_hero_augment_comps_excluded_after_other_pick():
    st = dataclasses.replace(load("2-1"), augments=["法师之环"], augment_choices=[])
    options, _ = advise(st)
    renekton = [o for o in options if any(r["key"] == "DA_Renekton19_HeroAugment" for r in o.card.requirements)]
    assert renekton and all(o.excluded for o in renekton)


def test_late_game_keeps_current_comp():
    # 4-1 已经有阿萝拉、牛头、梅尔、派克：继续玩阿萝拉，升 8；钱不够大 D 时建议下回合再 D
    options, plan = advise(load("4-1"))
    assert "阿萝拉" in plan.option.name
    kinds = [a.kind for a in plan.actions]
    assert "level" in kinds
    assert any(a.kind == "buy" and "阿萝拉" in a.text for a in plan.actions)
    assert not any(a.kind == "sell" and "阿萝拉" in a.text for a in plan.actions)


def test_reroll_roll_probability_is_exact():
    # 指定 6 护卫：剧本 3-2 拉 6 大 D 到烈娜塔二星，D 牌概率由精确计算给出
    options, plan = advise(load("3-2"), comp="护卫 烈娜塔")
    roll = [a for a in plan.actions if a.kind == "roll"]
    assert roll and "概率" in roll[0].detail
    assert roll[0].quote == "3-2拉6D到烈娜塔和内瑟斯二星"


def test_options_are_ranked_and_explained():
    options, plan = advise(load("3-2"))
    live = [o for o in options if o.excluded is None]
    assert len(live) > 10
    assert [o.score for o in live] == sorted(o.score for o in live)
    for o in live:
        assert 0.0 <= o.p_reach <= 1.0
        assert abs(o.score - o.base - sum(v for _, v in o.adjustments)) < 1e-9


def test_late_fast9_no_overbuy_or_duplicate_item():
    # 5-1 古典乐 烬：烬已经 2 星（目标星级）并带着无尽之刃 —— 不再买烬，也不再合第二把无尽之刃
    options, plan = advise(load("5-1"))
    assert "烬" in plan.option.name
    assert any(a.kind == "level" and "9" in a.text for a in plan.actions)
    assert not any(a.kind == "buy" and "烬" in a.text for a in plan.actions)
    assert any(a.kind == "buy" and "梅尔" in a.text for a in plan.actions)
    assert not any(a.kind == "item" and "无尽之刃" in a.text for a in plan.actions)


def test_low_hp_rolls_to_stabilize():
    # 4-2 只剩 22 血：要 D 牌稳血（保留不超过 10 金币），并说明三星目标这轮多半追不到
    options, plan = advise(GameState.load("examples/state_4-2_lowhp.json", SD))
    roll = [a for a in plan.actions if a.kind == "roll"]
    assert roll and "保留 10" in roll[0].text and "稳血" in roll[0].detail
    assert "雷克顿" in plan.option.name


def test_hero_augment_not_picked_for_other_comp():
    # 4-1 玩阿萝拉：雷克顿专属海克斯（评级 S）对阿萝拉没用，应选别的
    st = dataclasses.replace(load("4-1"), augment_choices=["救生员值班中", "C位的觉悟", "志存高远"])
    _, plan = advise(st)
    aug = [a for a in plan.actions if a.kind == "augment"]
    assert aug and "救生员值班中" not in aug[0].text
    assert "阿萝拉" in plan.option.name


def test_next_playbook_step_hint():
    # 有剧本时要告诉玩家接下来做什么（2-1 雷克顿：3-1 升 6）
    _, plan = advise(load("2-1"))
    assert plan.option.playbook is not None
    assert any(a.kind == "note" and a.text.startswith("接下来：") for a in plan.actions)


def test_late_complete_board_does_not_pivot():
    # 6-2 已经 10 级、国风霞成型（霞 2 星）：不转阵容；已达成的目标成型概率为 100%
    _, plan = advise(GameState.load("examples/state_6-2_lv10.json", SD))
    assert "霞" in plan.option.name
    assert plan.option.goals[0].p == 1.0
    assert not any("速 9 要扛到后期" in label for label, _ in plan.option.adjustments)


def test_off_meta_late_board_keeps_units():
    # 6-1 现有阵容不在统计阵容里：提示保持现有阵容，场上棋子能升星就买，不卖备战席上的同名棋子
    _, plan = advise(GameState.load("examples/state_6-1_offmeta.json", SD))
    assert any(a.kind == "note" and "现有阵容" in a.text for a in plan.actions)
    assert any(a.kind == "buy" and "蔚" in a.text for a in plan.actions)
    assert not any(a.kind == "sell" and "蔚" in a.text for a in plan.actions)


def test_fixed_count_roll_for_unlock():
    # K/DA 剧本：2 阶段选秀前刷新 4 次解锁萨勒芬妮 —— 按次数刷新，不做找牌的 D 牌计算
    d = {"set": 19, "stage": "2-1", "level": 4, "gold": 20, "hp": 90,
         "board": [{"unit": "妮蔻", "star": 2}, "古拉加斯", "阿卡丽(K/DA)"], "shop": ["妮蔻"]}
    _, plan = advise(GameState.from_dict(d, SD), comp="K/DA 妮蔻")
    roll = [a for a in plan.actions if a.kind == "roll"]
    assert roll and roll[0].text == "刷新 4 次"
    assert not any("下回合再大 D" in a.text for a in plan.actions)


def test_advise_json_output(capsys):
    import json

    from jcc.__main__ import main

    main(["advise", "examples/state_4-1.json", "--json", "--top", "3"])
    out = json.loads(capsys.readouterr().out)
    assert "阿萝拉" in out["target"]["name"]
    assert out["actions"] and {"kind", "text", "detail", "quote"} <= set(out["actions"][0])
    assert len(out["options"]) == 3


def test_duplicate_comp_names_are_disambiguated():
    from jcc.knowledge import CompUnit, _disambiguate, load_knowledge

    kn = load_knowledge(19)
    base = kn.comp("古典乐 烬")
    a = dataclasses.replace(base, id="aaaaaaaa", name="X")
    b = dataclasses.replace(base, id="bbbbbbbb", name="X", units=list(base.units) + [CompUnit(base.units[0].key, 2, True, None, [])])
    c = dataclasses.replace(base, id="cccccccc", name="Y")
    d = dataclasses.replace(base, id="dddddddd", name="Y")
    _disambiguate(kn.sd, [a, b, c, d])
    first = kn.sd.champions[base.units[0].key].display
    assert a.name == "X" and b.name == f"X（双{first}）"
    assert {c.name, d.name} == {"Y（cccccc）", "Y（dddddd）"}
