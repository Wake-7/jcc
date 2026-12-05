import json

from jcc.play import Session
from jcc.state import GameState


def _session(path="examples/state_2-1.json"):
    s = Session(GameState.load(path))
    return s


def test_buy_merges_and_spends_gold():
    s = Session()
    for cmd in ["回合 2-1", "级 4", "金 20", "场 阿萝拉", "备 阿萝拉", "店 阿萝拉 - - - -"]:
        assert not s.execute(cmd).startswith("✗"), cmd
    out = s.execute("买 阿萝拉")
    assert "升到 2 星" in out
    st = s.state
    assert [(u.key, u.star) for u in st.board] == [(s.sd.champion("阿萝拉").key, 2)] and not st.bench
    assert st.gold == 20 - s.sd.champion("阿萝拉").cost and st.shop[0] is None


def test_errors_do_not_change_state_and_undo_works():
    s = Session()
    s.execute("金 1")
    assert s.execute("买 阿萝拉").startswith("✗") and s.state.gold == 1 and not s.state.bench
    assert s.execute("买 不存在的棋子").startswith("✗")
    s.execute("金 30")
    s.execute("撤")
    assert s.state.gold == 1


def test_next_round_income_xp_and_streak():
    s = Session()
    for cmd in ["回合 2-5", "级 5 18", "金 50", "连 2"]:
        s.execute(cmd)
    out = s.execute("过 胜")
    st = s.state
    # 基础 5 + 利息 5 + 3 连胜 1 + 胜场 1
    assert st.stage == "2-6" and st.streak == 3 and st.gold == 62, out
    assert st.level == 6 and st.xp == 0 and "升到 6 级" in out
    s.execute("过 败")
    assert s.state.streak == -1


def test_sell_refund_and_items_return():
    s = Session()
    s.execute("场 阿萝拉2 无用大棒")
    cost = s.sd.champion("阿萝拉").cost
    s.execute("卖 阿萝拉")
    assert s.state.gold == cost * 3 - 1 and s.state.item_components == ["无用大棒"]


def test_equip_consumes_components():
    s = Session()
    s.execute("场 阿萝拉")
    s.execute("散 无用大棒 女神之泪 拳套")
    s.execute("装 阿萝拉 大天使之杖")
    assert s.state.board[0].items == ["大天使之杖"] and s.state.item_components == ["拳套"]


def test_advise_and_draft(tmp_path, monkeypatch):
    import jcc.play as play

    monkeypatch.setattr(play, "DRAFTS_DIR", tmp_path)
    s = _session()
    s.execute("选 法师之环 救生员值班中 志存高远")
    out = s.execute("建议")
    assert out.startswith("1. 选海克斯")
    s.execute("存 " + str(tmp_path / "st.json"))
    again = GameState.load(tmp_path / "st.json")
    assert again.board == s.state.board and again.augment_choices == s.state.augment_choices
    s.execute("题 x")
    d = json.loads(next(tmp_path.glob("live_x_*.json")).read_text(encoding="utf-8"))
    assert d["expect"] == {} and d["state"]["stage"] == s.state.stage


def test_pinyin_names_and_ascii_commands():
    import pytest

    pytest.importorskip("pypinyin")
    s = Session()
    sd = s.sd
    assert sd.champion("阿罗拉").name_zh == "阿萝拉"  # 语音识别常见的同音字
    assert sd.champion("all").name_zh == "阿萝拉"  # 首字母
    assert sd.champion("aluola").name_zh == "阿萝拉"  # 全拼
    assert sd.champion("jinks").name_zh == "金克丝" and sd.champion("jiaks").name_zh == "贾克斯"  # 混写
    with pytest.raises(KeyError, match="歧义"):
        sd.champion("jks")
    assert sd.items[sd.item_key("wydb")]["name_zh"] == "无用大棒"
    for cmd in ["r 2-1", "lv 4", "g 20", "bd all", "bc all", "d all an - yzre kt", "it wydb nszl", "ch fszh"]:
        assert not s.execute(cmd).startswith("✗"), cmd
    assert "升到 2 星" in s.execute("b all")
    assert s.state.augment_choices == ["法师之环"] and s.state.shop[0] is None
    s.execute("n w")
    assert s.state.stage == "2-2" and s.state.streak == 1


def test_advice_is_operations_only():
    s = _session()
    out = s.execute("建议")
    lines = out.splitlines()
    assert lines[0].startswith("1. 选海克斯：") and all(l[0].isdigit() for l in lines)
    assert "阵容" not in out and "——" not in out  # 默认不谈阵容、不带理由
    assert "参考阵容" in s.execute("建议 详细") and "理由" in s.execute("a+")
    s.execute("选")
    s.execute("店 - - - - -")
    out = s.execute("建议")
    assert "先录商店" in out and "把三选一录进来" in out


def test_augment_near_homophone():
    import pytest

    pytest.importorskip("pypinyin")
    s = _session()
    assert s.execute("选 不侦查不辩证 法师之环 志存高远").startswith("三选一：不侦察，不变阵")
    assert "是不是" in s.execute("选 不侦查 法师之环")
