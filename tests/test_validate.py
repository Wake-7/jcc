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
