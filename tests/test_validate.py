from jcc.engine import target
from jcc.validate import load_cases, run_all, run_case, score, sweep


def test_seed_cases_pass():
    results = run_all(load_cases())
    assert results and all(r.error is None for r in results)
    assert score(results) == 1.0


def test_wrong_expectation_fails_and_bad_case_reports_error():
    case = {"id": "x", "state_file": "examples/state_4-1.json",
            "expect": {"level": False, "roll": "all_in", "sell": ["阿萝拉"]}}
    r = run_case(case)
    assert r.error is None and r.passed == 0 and len(r.checks) == 3
    bad = run_case({"id": "bad", "state": {"stage": "2-1", "level": 4, "gold": 10, "board": ["不存在的棋子"]}})
    assert bad.error and score([bad]) == 0.0


def test_sweep_restores_parameters():
    before = target.SWITCH_COST
    out = sweep(load_cases(), {"target.SWITCH_COST": [0.2, 2.0]})
    assert len(out) == 2 and target.SWITCH_COST == before


def test_baseline_answers_scored_with_same_checks():
    from jcc.validate import prompt, run_baselines

    case = {"id": "b", "state_file": "examples/state_4-1.json",
            "expect": {"comp": ["阿萝拉"], "level": True, "roll": "no", "buy": ["阿萝拉"], "not_sell": ["阿萝拉"]},
            "baselines": {"llm": {"comp": "阿萝拉法师", "level": False, "roll": "yes", "keep_gold": 0,
                                  "buy": ["阿萝拉"], "sell": ["阿萝拉"]}}}
    rs = run_baselines([case])["llm"]
    ok = {c.name: c.ok for c in rs[0].checks}
    assert ok == {"阵容": True, "升级": False, "D 牌": False, "要买 阿萝拉": True, "不卖 阿萝拉": False}
    text = prompt(case)
    assert "4-1" in text and "阿萝拉" in text and '"keep_gold"' in text


def test_drafts_load_in_engine():
    import importlib.util
    import random
    from pathlib import Path

    from jcc.knowledge import load_knowledge

    spec = importlib.util.spec_from_file_location("drafts", Path("tools/make_case_drafts.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    kn = load_knowledge(19)
    rng = random.Random(1)
    for i, st in enumerate(["2-1", "3-2", "4-2", "5-1"]):
        d = m.draft(kn, rng, i, st)
        assert d and d["expect"] == {} and d["state"]["stage"] == st
        r = run_case(d)
        assert r.error is None
        assert ("augment_choices" in d) == (st in m.AUGMENT_ROUNDS)
