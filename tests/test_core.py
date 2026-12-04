import math

import pytest

from jcc.data import load_set
from jcc.econ import gold_to_level, interest, player_damage, round_income, streak_bonus
from jcc.rolldown import Target, rolldown, rolldown_monte_carlo
from jcc.shop import ShopModel
from jcc.state import GameState

SD = load_set(19)
EXAMPLE = "examples/state_3-2.json"


def full_pool():
    return {k: SD.pool_size(c.cost) for k, c in SD.champions.items() if SD.pool_size(c.cost)}


# ---------- 数据 ----------
def test_counts():
    assert len(SD.champions) == 94
    assert sum(c.unlockable for c in SD.champions.values()) == 32
    assert {c.cost for c in SD.champions.values()} == {1, 2, 3, 4, 5, 7}


def test_shop_odds_sum_to_100():
    for lv, odds in SD.rules["shop_odds"].items():
        if not lv.startswith("_"):
            assert sum(odds) == 100, lv


def test_name_lookup():
    assert SD.champion("安妮").cost == 2
    assert SD.champion("Annie").key == SD.champion("安妮").key
    assert SD.champion("阿卡丽(K/DA)").key == "DA_AkaliKDA19"
    with pytest.raises(KeyError, match="歧义"):
        SD.champion("阿卡丽")


def test_unlockable_not_in_shop_until_unlocked():
    lulu = SD.champion("Lulu")
    assert lulu.unlockable
    assert lulu not in SD.shop_champions()
    assert lulu in SD.shop_champions({lulu.key})
    assert all(c.cost <= 5 for c in SD.shop_champions({k for k in SD.champions}))


# ---------- 经济 ----------
def test_econ():
    assert interest(SD, 9) == 0 and interest(SD, 37) == 3 and interest(SD, 90) == 5
    assert streak_bonus(SD, 1) == 0 and streak_bonus(SD, -3) == 1 and streak_bonus(SD, 5) == 2
    assert streak_bonus(SD, 9) == 3
    assert round_income(SD, 52, "3-2", -3, won=False) == 5 + 5 + 1
    assert gold_to_level(SD, 6, 4, 7) == 32  # 还差 32 经验 = 8 次 × 4 金币
    assert gold_to_level(SD, 7, 0, 8) == 60
    assert player_damage(SD, 4, 3) == 10


# ---------- 局面 ----------
def test_state_pool():
    st = GameState.load(EXAMPLE, SD)
    annie = SD.champion("安妮").key
    assert st.owned_copies(SD, annie) == 4  # 2 星 + 1 星
    # 自己 4 张 + 对手 1 + 3 张
    assert st.remaining_pool(SD)[annie] == 25 - 8


# ---------- 商店 ----------
def test_slot_prob_formula():
    shop = ShopModel.build(SD, 6, full_pool())
    annie = SD.champion("安妮").key
    n2 = sum(1 for c in SD.shop_champions() if c.cost == 2)
    assert math.isclose(shop.slot_prob(annie), 0.40 * 25 / (25 * n2))
    assert shop.slot_prob(SD.champion("Lulu").key) == 0.0  # 未解锁


# ---------- D 牌 ----------
def test_single_roll_exact():
    shop = ShopModel.build(SD, 6, full_pool())
    annie = SD.champion("安妮").key
    p = shop.slot_prob(annie)
    r = rolldown(shop, 4, [Target(annie, 1)])  # 4 金币：刷一次（2），命中再买（2）
    assert math.isclose(r.p_all, 1 - (1 - p) ** 5)
    assert math.isclose(sum(r.gold_left_dist.values()), 1.0)
    # 第一次没中还剩 2 金币，会再刷一次（刷到也买不起）
    assert math.isclose(r.expected_rolls, 1 + (1 - p) ** 5)


def test_not_enough_gold_to_buy():
    shop = ShopModel.build(SD, 6, full_pool())
    annie = SD.champion("安妮").key
    r = rolldown(shop, 3, [Target(annie, 1)])  # 刷新后只剩 1 金币，买不起 2 费
    assert r.p_all == 0.0


def test_current_shop_is_bought_first():
    shop = ShopModel.build(SD, 6, full_pool())
    annie = SD.champion("安妮").key
    r = rolldown(shop, 10, [Target(annie, 2)], stop_gold=100, current_shop=[annie, annie, None, None, None])
    assert r.p_all == 1.0 and r.expected_rolls == 0 and r.expected_gold_left == 6


@pytest.mark.parametrize(
    "level,gold,specs,stop",
    [
        (6, 52, [("安妮", 9, 4), ("伊泽瑞尔", 9, 2)], 0),
        (7, 40, [("布隆", 9, 3)], 10),
        (8, 60, [("阿狸", 3, 1), ("盖伦", 3, 0)], 0),
        (5, 30, [("卡特琳娜", 9, 6)], 0),
    ],
)
def test_dp_matches_monte_carlo(level, gold, specs, stop):
    st = GameState.load(EXAMPLE, SD)
    shop = ShopModel.build(SD, level, st.remaining_pool(SD))
    targets = [Target(SD.champion(n).key, w, h) for n, w, h in specs]
    dp = rolldown(shop, gold, targets, stop_gold=stop)
    n = 20000
    mc = rolldown_monte_carlo(shop, gold, targets, stop_gold=stop, n=n, seed=1)
    for a, b in zip([dp.p_all, *dp.p_each], [mc.p_all, *mc.p_each]):
        tol = 4 * math.sqrt(max(a * (1 - a), 1e-4) / n)
        assert abs(a - b) < tol, (a, b)
    assert abs(dp.expected_gold_left - mc.expected_gold_left) < 0.3
    assert abs(dp.expected_rolls - mc.expected_rolls) < 0.15
