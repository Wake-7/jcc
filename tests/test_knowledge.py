import pytest

from jcc.knowledge import load_knowledge

KN = load_knowledge(19)
SD = KN.sd


def test_comps_loaded():
    assert len(KN.comps) >= 20
    for c in KN.comps:
        assert 1 <= c.avg_placement <= 8
        assert c.guide, c.name
        for u in c.units:
            assert u.key in SD.champions, (c.name, u.key)
            for i in u.items:
                assert i in SD.items, (c.name, i)
        for k, star in c.star_targets():
            assert k in SD.champions and star in (1, 2, 3)


def test_comp_lookup():
    c = KN.comps[0]
    assert KN.comp(c.id) is c
    assert KN.comp(c.id[:8]) is c
    names = [x.name for x in KN.comps]
    unique = next(x for x in KN.comps if names.count(x.name) == 1)
    assert KN.comp(unique.name) is unique
    dup = next((n for n in names if names.count(n) > 1), None)
    if dup:
        with pytest.raises(KeyError, match="多个匹配"):
            KN.comp(dup)
    with pytest.raises(KeyError, match="找不到"):
        KN.comp("不存在的阵容")


def test_reroll_comp_has_roll_plan():
    rerolls = [c for c in KN.comps if c.is_reroll and c.completion]
    assert rerolls
    for c in rerolls:
        # 统计上的成型等级可能比 D 牌等级高 1（例如 5 级开 D、6 级才追满）
        assert c.roll_level <= c.completion["level"] <= c.roll_level + 1, c.name
        assert c.completion["roll_gold"] > 0


def test_augment_tags():
    a = KN.augment("法师之环")
    assert "DA_Arcanist19" in a.traits
    assert "DA_Swain19" in a.champions
    assert "装备" in a.categories and "羁绊" in a.categories
    hero = KN.augment("救生员值班中")
    assert hero.champions == ["DA_Renekton19"]
    graded = [x for x in KN.augments.values() if x.grade]
    assert len(graded) > 300
    assert {x.grade for x in graded} <= {"OP", "S", "A", "B", "C", "D"}
