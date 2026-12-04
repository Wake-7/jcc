import copy
import json

import pytest

from jcc.data import DATA_ROOT, load_set
from jcc.knowledge import load_knowledge
from jcc.playbook import PlaybookError, load_playbooks, match_comp, parse_playbook

SD = load_set(19)
PBS = load_playbooks(19)
GUIDES = {g["id"]: g for g in json.loads((DATA_ROOT / "s19/guides/datatft.json").read_text(encoding="utf-8"))["guides"]}
RAW = json.loads((DATA_ROOT / "s19/guides/playbooks.json").read_text(encoding="utf-8"))["playbooks"]


def test_every_guide_has_a_playbook():
    # 抓下来的每套热门阵容攻略都抽取了剧本，剧本也都能找到原文
    assert {p.source_id for p in PBS.items} == set(GUIDES)


def test_playbooks_are_consistent():
    for p in PBS.items:
        assert p.carry in SD.champions
        assert p.core and p.steps, p.name
        if p.style == "reroll":
            assert any(g.star == 3 for g in p.core), p.name
            assert p.roll_level in range(4, 8)
        # 前一步的等级不会比后一步高（同一阶段内升级是单调的）
        levels = [s.level for s in p.steps if s.do == "level" and s.level and not s.condition]
        assert levels == sorted(levels), p.name


def test_aliases():
    assert SD.champion("露露").key == "DA_Lulu19"
    assert SD.champion("武器").key == "DA_Jax19"
    assert SD.trait_key("kda") == "DA_KDA19"
    assert SD.item_key("羊刀") == "DA_GuinsoosRageblade"
    assert SD.item_key("大剑") == "DA_Component_BFSword"


def _mutate(index, f):
    raw = copy.deepcopy(RAW[index])
    f(raw)
    return parse_playbook(SD, raw, GUIDES[raw["source_id"]])


def test_validator_rejects_invented_quote():
    i = next(i for i, r in enumerate(RAW) if r["source_id"] == 16355)
    with pytest.raises(PlaybookError, match="引用不在攻略原文里"):
        _mutate(i, lambda r: r["steps"][0].update(quote="3-1拉7搜卡"))


@pytest.mark.parametrize(
    "f, msg",
    [
        (lambda r: r["steps"][1].update(until=["不存在的棋子:2"]), "找不到棋子"),
        (lambda r: r["steps"][0].update(at="3.1"), "3-2 或 4"),
        (lambda r: r.update(roll_level=8), "和标签"),
        (lambda r: r["steps"][0].update(gold=3), "未知字段"),
        (lambda r: r["open"].update(augments=["不存在"]), "海克斯"),
        (lambda r: r["steps"][1].update(until=[]), "没有停止条件"),
    ],
)
def test_validator_rejects_bad_fields(f, msg):
    i = next(i for i, r in enumerate(RAW) if r["source_id"] == 16355)
    with pytest.raises(PlaybookError, match=msg):
        _mutate(i, f)


def test_renekton_playbook():
    p = PBS.find("雷克顿专属强化")
    assert p.open["hero_augment_required"]
    assert p.open["augments"] == ["DA_Renekton19_HeroAugment"]
    first_roll = next(s for s in p.steps if s.do == "roll")
    assert first_roll.at == "3-1" and first_roll.level == 6
    assert [(g.unit, g.star) for g in first_roll.until] == [("DA_Renekton19", 2), ("DA_Ashe19", 2)]


def test_find():
    assert PBS.find("16355").name == "雷克顿专属强化"
    assert PBS.find("牛头").carry == "DA_Aurora19"
    with pytest.raises(KeyError, match="多个匹配"):
        PBS.find("薇恩")


def test_match_comp():
    kn = load_knowledge(19)
    matched = {p.name: match_comp(p, kn.comps)[0] for p in PBS.items}
    assert matched["雷克顿专属强化"].carry.key == "DA_Renekton19"
    assert matched["7离子火花金克丝"].name.startswith("离子火花")
    assert matched["爵士乐猫咪金克丝"].name.startswith("爵士乐")
    assert matched["真实伤害 亚索"].name.startswith("真实伤害")
    # 7 费娑娜速 10 没有对应统计，不能硬配
    assert matched["合奏十七 娑娜"] is None
    for name, c in matched.items():
        if c is not None:
            assert c.is_reroll == (PBS.find(name).style == "reroll"), name
