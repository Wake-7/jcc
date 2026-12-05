"""命令行入口。

    python -m jcc odds --level 7
    python -m jcc info examples/state_3-2.json
    python -m jcc roll examples/state_3-2.json --target 安妮:3 --target 伊泽瑞尔:3 --stop 10
    python -m jcc roll examples/state_3-2.json --target 安妮:3 --sweep
    python -m jcc comps
    python -m jcc comp "迅击鼓手 雷克顿"
    python -m jcc augment 法师之环
    python -m jcc unit 阿萝拉
    python -m jcc validate
    python -m jcc playbooks
    python -m jcc playbook 雷克顿专属强化
    python -m jcc advise examples/state_3-2.json
    python -m jcc advise examples/state_2-1.json --augments 法师之环 救生员值班中 志存高远
目标写法：名字:星级（3 星 = 9 张），或 名字=张数。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .data import SetData, load_set
from .econ import gold_to_level, interest, xp_to_next
from .knowledge import load_knowledge
from .playbook import PHASES, STREAKS, load_playbooks, match_comp
from .rolldown import Target, rolldown, rolldown_monte_carlo
from .shop import ShopModel
from .state import GameState


def parse_target(sd: SetData, state: GameState, spec: str) -> Target:
    if "=" in spec:
        name, n = spec.split("=", 1)
        want = int(n)
    elif ":" in spec or "：" in spec:
        name, star = spec.replace("：", ":").split(":", 1)
        want = sd.star_copies(int(star.rstrip("星")))
    else:
        name, want = spec, sd.star_copies(2)
    key = sd.champion(name).key
    return Target(key, want, state.owned_copies(sd, key))


def cmd_odds(args) -> None:
    sd = load_set(args.set)
    odds = sd.shop_odds(args.level)
    print(f"S{sd.set_number}（{sd.version}）{args.level} 级商店概率")
    print("费用  概率   可出现棋子数  每个棋子张数  该档总张数（满池）")
    for cost in range(1, 6):
        n_units = sum(1 for c in sd.shop_champions() if c.cost == cost)
        size = sd.pool_size(cost)
        print(f"{cost} 费  {odds[cost - 1] * 100:5.1f}%  {n_units:>8}      {size:>8}      {n_units * size:>8}")
    sevens = [c for c in sd.champions.values() if c.cost == 7]
    if sevens:
        names = "、".join(c.display for c in sevens)
        print(f"7 费（{names}）需要解锁，解锁后计入 5 费档，每个 {sd.pool_size(7)} 张（暂定规则）")


def cmd_info(args) -> None:
    sd = load_set(args.set)
    st = GameState.load(args.state, sd)
    shop = ShopModel.build(sd, st.level, st.remaining_pool(sd), st.unlocked)
    lv_args = dict(can_reach_11=st.can_reach_11(sd), opening_event=st.opening_event)
    nxt = xp_to_next(sd, st.level, **lv_args)
    print(f"阶段 {st.stage}  等级 {st.level}（经验 {st.xp}/{nxt if nxt is not None else '满级'}）  "
          f"金币 {st.gold}  血量 {st.hp}")
    if st.opening_event:
        print(f"开局事件：{st.opening_event}")
    if lv_args["can_reach_11"]:
        print("携带【异兽绘卷】：10 级后可升到 11 级（需要 999 经验）；连续输掉 2 场玩家对战会被吞噬")
    print(f"利息 +{interest(sd, st.gold)}", end="")
    if nxt and st.level >= sd.rules["max_level"]:
        # 10 → 11 级靠赢玩家对战拿经验（每赢一场 +250），能否用金币买经验待确认
        wins = -(-(nxt - st.xp) // 250)
        print(f"   升到 11 级还差 {nxt - st.xp} 经验，约需再赢 {wins} 场玩家对战")
    elif nxt:
        print(f"   直接升到 {st.level + 1} 级需要 {gold_to_level(sd, st.level, st.xp, st.level + 1, **lv_args)} 金币")
    else:
        print()
    print("\n我的棋子（卡池剩余 / 单次刷新出现概率 / 每次刷新期望张数）：")
    seen = []
    for u in st.my_units():
        if u.key in seen:
            continue
        seen.append(u.key)
        c = sd.champions[u.key]
        print(
            f"  {c.display:<8} {c.cost}费 持有 {st.owned_copies(sd, u.key)} 张  "
            f"卡池剩 {shop.pool.get(u.key, 0):>2} 张  "
            f"{shop.prob_seen_in_roll(u.key) * 100:5.1f}%  {shop.expected_per_roll(u.key):.3f}"
        )


def cmd_roll(args) -> None:
    sd = load_set(args.set)
    st = GameState.load(args.state, sd)
    level = args.level or st.level
    gold = args.gold if args.gold is not None else st.gold
    targets = [parse_target(sd, st, t) for t in args.target]
    shop = ShopModel.build(sd, level, st.remaining_pool(sd), st.unlocked)
    current = None if args.ignore_shop else st.shop

    print(f"{level} 级，{gold} 金币，目标：")
    for t in targets:
        c = sd.champions[t.key]
        print(f"  {c.display}（{c.cost}费）已有 {t.have} 张，目标 {t.want} 张，还差 {t.need} 张；卡池剩 {shop.pool.get(t.key, 0)} 张")

    if args.sweep:
        print("\n停手线  全部追到  剩余金币期望  刷新次数期望")
        for stop in range(0, gold + 1, args.step):
            r = rolldown(shop, gold, targets, stop_gold=stop, current_shop=current)
            print(f"{stop:>5}   {r.p_all * 100:6.1f}%   {r.expected_gold_left:8.1f}   {r.expected_rolls:8.1f}")
        return

    r = rolldown(shop, gold, targets, stop_gold=args.stop, current_shop=current)
    print(f"\n停手线 {args.stop} 金币：")
    print(f"  全部追到的概率 {r.p_all * 100:.1f}%")
    for t, p, e in zip(targets, r.p_each, r.expected_copies):
        print(f"  {sd.champions[t.key].display} 追到 {p * 100:.1f}%，期望买到 {e:.2f} 张")
    print(f"  期望剩余金币 {r.expected_gold_left:.1f}，期望刷新 {r.expected_rolls:.1f} 次")
    if args.mc:
        m = rolldown_monte_carlo(shop, gold, targets, stop_gold=args.stop, current_shop=current, n=args.mc)
        print(f"\n蒙特卡洛对照（{args.mc} 次）：全部追到 {m.p_all * 100:.1f}%，"
              f"期望剩余金币 {m.expected_gold_left:.1f}，期望刷新 {m.expected_rolls:.1f} 次")
        for t, p, e in zip(targets, m.p_each, m.expected_copies):
            print(f"  {sd.champions[t.key].display} 追到 {p * 100:.1f}%，期望买到 {e:.2f} 张")


def _names(sd: SetData, keys) -> str:
    out = []
    for k in keys:
        if k in sd.champions:
            out.append(sd.champions[k].display)
        elif k in sd.items:
            out.append(sd.items[k].get("name_zh") or k)
        elif k in sd.traits:
            out.append(sd.traits[k].get("name_zh") or k)
        else:
            out.append(k)
    return "、".join(out)


def cmd_comps(args) -> None:
    kn = load_knowledge(args.set)
    m = kn.meta
    print(f"S{args.set} 阵容统计：{m['patch']} 版本，{m['game_count']} 局，"
          f"段位 {m['filters']['tier']}，最近 {m['filters']['window']} 小时（OP.GG，{m['updated_at'][:10]}）")
    comps = sorted(kn.comps, key=lambda c: c.avg_placement)
    if not args.all:
        comps = [c for c in comps if c.games >= args.min_games]
    print("评级  平均名次  前四率   场次    打法        阵容（核心棋子）")
    for c in comps:
        core = _names(kn.sd, [f"{u.key}" for u in c.core_units])
        print(f"{c.tier:<4} {c.avg_placement:6.2f}   {c.top4_rate * 100:5.1f}%  {c.games:>6}  {c.style:<8}  {c.name}（{core}）")


def cmd_comp(args) -> None:
    kn = load_knowledge(args.set)
    sd = kn.sd
    c = kn.comp(args.name)
    print(f"{c.name}  [{c.tier}]  平均名次 {c.avg_placement:.2f}  前四率 {c.top4_rate * 100:.1f}%  "
          f"登顶率 {c.win_rate * 100:.1f}%  {c.games} 场")
    print(f"打法：{c.style}；终局 {c.final_level} 级")
    for r in c.requirements:
        print(f"需要：{r['name']}（{r['type']}）")
    cond = c.guide.get("conditions") or {}
    if cond.get("emblem"):
        print(f"可用纹章：{_names(sd, [cond['emblem']])}（出现率 {cond['emblem_rate'] * 100:.1f}%）")
    comp = c.completion
    if comp:
        print(f"成型：{comp['level']} 级追 {comp['target_star']} 星，成型率 {comp['reach_rate'] * 100:.1f}%，"
              f"平均 D 牌 {comp['roll_gold']} 金币，卡点：{_names(sd, [comp['bottleneck_unit']]) if comp['bottleneck_unit'] else '无'}")
    perf = c.guide.get("performance") or {}
    if perf.get("reached_avg_placement"):
        print(f"成型时平均名次 {perf['reached_avg_placement']:.2f}，没成型 {perf['stalled_avg_placement']:.2f}")
    print("\n棋子（星级 / 定位 / 推荐装备）：")
    for u in c.units:
        mark = "★" if u.core else " "
        role = {"carry": "主C", "tank": "坦克", "other": "其他"}.get(u.role or "", u.role or "")
        print(f" {mark} {sd.champions[u.key].display:<8} {u.star}星  {role:<4} {_names(sd, u.items)}")
    print("\n要追的星级：" + "、".join(f"{sd.champions[k].display}{s}星" for k, s in c.star_targets()))
    if c.core_components:
        print("散件需求：" + "、".join(f"{_names(sd, [x['key']])}×{x['copies']}" for x in c.core_components))
    if c.timeline:
        print("\n节奏（等级 / 阶段 / 平均刷新次数 / 常见棋子）：")
        for t in c.timeline:
            units = "、".join(f"{sd.champions[u['key']].display}{u['rate'] * 100:.0f}%" for u in t["units"][:6]
                              if u["key"] in sd.champions)
            rolls = f"{t['average_rolls']:.1f}" if t.get("average_rolls") is not None else "-"
            print(f"  {t['level']}级 {t['stage']}  刷新 {rolls:>4}  {units}")


def cmd_augment(args) -> None:
    kn = load_knowledge(args.set)
    a = kn.augment(args.name)
    tier = {"silver": "白银", "gold": "黄金", "prismatic": "棱彩"}.get(a.tier or "", a.tier)
    print(f"{a.name_zh}（{tier}）评级 {a.grade or '无'}")
    print(a.description)
    print(f"类别：{'、'.join(a.categories)}")
    for label, keys in (("关联羁绊", a.traits), ("关联棋子", a.champions), ("关联装备", a.items)):
        if keys:
            print(f"{label}：{_names(kn.sd, keys)}")
    related = [c for c in kn.comps if any(r["key"] == a.key for r in c.requirements)]
    if related:
        print("需要它的阵容：" + "、".join(c.name for c in related))


def cmd_playbooks(args) -> None:
    pbs = load_playbooks(args.set)
    kn = load_knowledge(args.set)
    print(f"运营剧本 {len(pbs.items)} 套（datatft 热门阵容攻略，LLM 抽取）")
    print("评级  平均名次  打法 / 剧本 / 对应的 OP.GG 阵容")
    for p in pbs.items:
        c, _ = match_comp(p, kn.comps)
        stat = f"{c.avg_placement:6.2f}" if c else "     —"
        print(f"{p.tier or '-':<4}  {stat}    {p.style_text}  {p.name}" + (f"  ← {c.name}" if c else ""))


def cmd_playbook(args) -> None:
    pbs = load_playbooks(args.set)
    kn = load_knowledge(args.set)
    sd = pbs.sd
    p = pbs.find(args.name)
    print(f"{p.name}  [{p.tier}]  {p.style_text}，主 C {sd.champions[p.carry].display}"
          f"（datatft 攻略 {p.source_id}）")
    joiner = " 或 " if p.core_any else "、"
    print("核心：" + joiner.join(g.text(sd) for g in p.core))
    c, overlap = match_comp(p, kn.comps)
    if c:
        print(f"对应统计：{c.name}（{c.style}），平均名次 {c.avg_placement:.2f}，前四率 {c.top4_rate * 100:.1f}%，"
              f"{c.games} 场，核心重合 {overlap * 100:.0f}%")
    else:
        print("对应统计：OP.GG 没有打法一致的阵容")

    o = p.open
    print("\n开启条件：")
    bits = []
    if o["augments"]:
        names = "、".join(sd.augments[a]["name_zh"] for a in o["augments"])
        bits.append(("必须拿到 " if o["hero_augment_required"] else "有 ") + names)
    if o["units"]:
        bits.append("前期有 " + "、".join(
            sd.champions[u].display + (f"{o['unit_stars'][u]}星" if u in o["unit_stars"] else "") for u in o["units"]))
    if o["traits"]:
        bits.append("有 " + "、".join(f"{t['count'] or ''}{sd.traits[t['key']]['name_zh']}" for t in o["traits"]))
    if o["items"]:
        bits.append("有装备 " + _names(sd, o["items"]))
    if o["item_type"]:
        bits.append({"AD": "物理装多", "AP": "法系装多"}[o["item_type"]])
    if o["econ_augment"]:
        bits.append("拿到经济海克斯")
    print("  " + "；".join(bits))
    print(f"  原文：{o['quote']}")

    e = p.early
    print("\n前期：" + f"{STREAKS[e['streak']]}" +
          (f"，过渡 " + "、".join(f"{t['count'] or ''}{sd.traits[t['key']]['name_zh']}" for t in e["traits"]) if e["traits"] else "") +
          (f"，选秀拿 {_names(sd, e['carousel'])}" if e["carousel"] else ""))

    for phase, label in PHASES.items():
        steps = p.phase_steps(phase)
        if not steps:
            continue
        print(f"\n{label}：")
        for i, st in enumerate(steps, start=1):
            print(f"  {i}. {st.describe(sd)}")
            if args.quotes:
                print(f"     原文：{st.quote}")
    if p.unlocks:
        print("\n解锁：" + "；".join(f"{sd.champions[u['unit']].display}（{u['how']}）" for u in p.unlocks))
    if p.late_adds:
        print("后期补充：" + _names(sd, p.late_adds))
    if p.notes:
        print("\n要点：")
        for n in p.notes:
            print(f"  · {n}")


KIND_LABEL = {"augment": "海克斯", "level": "升级", "buy": "买牌", "sell": "卖牌", "roll": "D 牌", "save": "存钱",
              "item": "装备", "note": "提示"}


def cmd_play(args) -> None:
    from .play import Session, repl

    session = Session(GameState.load(args.state) if args.state else None)
    script = Path(args.script).read_text(encoding="utf-8").splitlines() if args.script else None
    translator = None
    if args.llm:
        try:
            from .nl import make_translator

            translator = make_translator(session)
        except ImportError:
            sys.exit("--llm 需要先安装：pip install anthropic（Anthropic）或 pip install openai（Gemini）")
    repl(session, script, translator)


def cmd_advise(args) -> None:
    from .engine import advise

    sd = load_set(args.set)
    state = GameState.load(args.state, sd)
    choices = args.augments or None
    options, plan = advise(state, choices, comp=args.comp)
    if args.json:
        import json

        def opt_json(o):
            return {"id": o.card.id, "name": o.name, "style": o.style_text, "score": round(o.score, 3),
                    "base": round(o.base, 3), "p_reach": round(o.p_reach, 3),
                    "goals": [{"unit": sd.champions[g.key].display, "star": g.star, "p": round(g.p, 3)} for g in o.goals],
                    "adjustments": [{"why": k, "value": v} for k, v in o.adjustments],
                    "playbook": o.playbook.name if o.playbook else None}

        out = {
            "state": {"stage": state.stage, "level": state.level, "gold": state.gold, "hp": state.hp},
            "target": opt_json(plan.option),
            "actions": [{"kind": a.kind, "text": a.text, "detail": a.detail, "quote": a.quote} for a in plan.actions],
            "options": [opt_json(o) for o in options if o.excluded is None][: args.top],
            "excluded": [{"name": o.name, "why": o.excluded} for o in options if o.excluded],
        }
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return
    print(f"局面：{state.stage}，{state.level} 级，{state.gold} 金币，{state.hp} 血")
    print("\n候选阵容（预期名次越小越好）：")
    shown = [o for o in options if o.excluded is None][: args.top]
    for i, o in enumerate(shown, start=1):
        goals = "、".join(f"{sd.champions[g.key].display}{g.star}星{g.p * 100:.0f}%" for g in o.goals)
        mark = "→" if o is plan.option else " "
        print(f"{mark}{i}. {o.score:.2f}  {o.name}（{o.style_text}）  成型：{goals}")
        for label, v in o.adjustments:
            print(f"       {'+' if v >= 0 else '−'}{abs(v):.2f} {label}")
    excluded = [o for o in options if o.excluded]
    if excluded:
        print("  排除：" + "；".join(f"{o.name}（{o.excluded}）" for o in excluded))
    o = plan.option
    print(f"\n目标：{o.name}" + (f"，运营剧本《{o.playbook.name}》" if o.playbook else "（无剧本，按统计节奏）"))
    print("本回合：")
    for i, a in enumerate(plan.actions, start=1):
        print(f"  {i}. [{KIND_LABEL.get(a.kind, a.kind)}] {a.text}" + (f" —— {a.detail}" if a.detail else ""))
        if a.quote and args.quotes:
            print(f"       攻略原文：{a.quote}")


def cmd_unit(args) -> None:
    kn = load_knowledge(args.set)
    sd = kn.sd
    c = sd.champion(args.name)
    r = kn.riot
    if not r:
        sys.exit("没有 Riot 统计：先运行 tools/fetch_riot.py 和 tools/riot_stats.py")
    print(f"{c.display}（{c.cost} 费）Riot 排位统计：{r['matches']} 场，{r['from']} – {r['to']}")
    u = r["units"].get(c.key)
    if not u:
        print("样本太少")
        return
    print(f"出场 {u['n']} 次，平均名次 {u['avg']:.2f}，前四率 {u['top4']:.0%}")
    for star, d in u["stars"].items():
        print(f"  {star} 星：{d['n']} 次，平均名次 {d['avg']:.2f}，前四率 {d['top4']:.0%}")
    rows = kn.unit_item_stats(c.key, args.min)
    if rows:
        print(f"装备（至少 {args.min} 次，按样本收缩后的名次差排序，负数 = 带了更好）：")
        for it, d, shrunk in rows[: args.top]:
            name = sd.items.get(it, {}).get("name_zh") or it
            print(f"  {name}：{d['n']} 次，平均名次 {d['avg']:.2f}，差 {d['delta']:+.2f}（收缩后 {shrunk:+.2f}）")


def cmd_validate(args) -> None:
    from pathlib import Path

    from .validate import CASES_DIR, load_cases, prompt, run_all, run_baselines, score, sweep

    cases = load_cases(Path(args.dir) if args.dir else CASES_DIR)
    if not cases:
        sys.exit("没有题目：在 validation/cases/ 下放 JSON（格式见 docs/validation.md）")
    if args.prompt:
        case = next((c for c in cases if c["id"] == args.prompt), None)
        if case is None:
            sys.exit(f"没有题目 {args.prompt}：" + "、".join(c["id"] for c in cases))
        print(prompt(case))
        return
    if args.sweep:
        grid = {}
        for spec in args.sweep:
            name, vals = spec.split("=", 1)
            grid[name] = [float(v) for v in vals.split(",")]
        print(f"{len(cases)} 题，参数组合 {len(list(__import__('itertools').product(*grid.values())))} 个：")
        for combo, sc in sweep(cases, grid):
            print(f"  {sc * 100:5.1f}%  " + "  ".join(f"{k}={v:g}" for k, v in combo.items()))
        return
    results = run_all(cases)
    for r in results:
        if r.error:
            print(f"✗ {r.id}：题目出错 {r.error}")
            continue
        mark = "✓" if r.passed == len(r.checks) else "✗"
        print(f"{mark} {r.id}：{r.passed}/{len(r.checks)}")
        for c in r.checks:
            if not c.ok or args.verbose:
                print(f"    {'通过' if c.ok else '不符'} {c.name}：期望 {c.want}，引擎 {c.got}")
    print(f"\n引擎加权得分 {score(results) * 100:.1f}%（{len(results)} 题）")
    for name, rs in run_baselines(cases).items():
        answered = sum(r.error is None for r in rs)
        print(f"对照组 {name}：{score(rs) * 100:.1f}%（回答了 {answered} 题，没回答的算 0 分）")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m jcc", description="金铲铲 AI 工具（S19）")
    ap.add_argument("--set", type=int, default=19)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("odds", help="查看某等级商店概率和卡池")
    p.add_argument("--level", type=int, required=True)
    p.set_defaults(func=cmd_odds)

    p = sub.add_parser("info", help="局面概览")
    p.add_argument("state")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("roll", help="D 牌命中率")
    p.add_argument("state")
    p.add_argument("--target", action="append", required=True, help="名字:星级 或 名字=张数，可重复")
    p.add_argument("--stop", type=int, default=0, help="停手线（金币低于此值不再刷新）")
    p.add_argument("--gold", type=int, help="覆盖局面里的金币")
    p.add_argument("--level", type=int, help="覆盖局面里的等级")
    p.add_argument("--ignore-shop", action="store_true", help="不考虑当前商店")
    p.add_argument("--sweep", action="store_true", help="列出不同停手线下的结果")
    p.add_argument("--step", type=int, default=10)
    p.add_argument("--mc", type=int, default=0, help="附加蒙特卡洛验证的次数")
    p.set_defaults(func=cmd_roll)

    p = sub.add_parser("comps", help="阵容统计列表")
    p.add_argument("--min-games", type=int, default=1000)
    p.add_argument("--all", action="store_true", help="包括样本少的阵容")
    p.set_defaults(func=cmd_comps)

    p = sub.add_parser("comp", help="查看一套阵容的运营卡片")
    p.add_argument("name")
    p.set_defaults(func=cmd_comp)

    p = sub.add_parser("augment", help="查看海克斯评级和标签")
    p.add_argument("name")
    p.set_defaults(func=cmd_augment)

    p = sub.add_parser("unit", help="查看棋子的 Riot 排位统计（星级、装备）")
    p.add_argument("name")
    p.add_argument("--min", type=int, default=30, help="装备至少出现多少次")
    p.add_argument("--top", type=int, default=12)
    p.set_defaults(func=cmd_unit)

    p = sub.add_parser("validate", help="用验证题库（专家答案）检查引擎，或扫描经验参数")
    p.add_argument("--dir", help="题目目录，默认 validation/cases")
    p.add_argument("--sweep", action="append", help="参数=值1,值2,…，可重复，例如 target.SWITCH_COST=0.4,0.8")
    p.add_argument("-v", "--verbose", action="store_true", help="通过的检查项也列出")
    p.add_argument("--prompt", metavar="题号", help="输出这道题给大模型的提问文本（对照组用）")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("playbooks", help="运营剧本列表（攻略抽取）")
    p.set_defaults(func=cmd_playbooks)

    p = sub.add_parser("playbook", help="查看一套阵容的运营剧本")
    p.add_argument("name", help="剧本名、datatft id 或主 C 名字")
    p.add_argument("--quotes", action="store_true", help="每一步附攻略原文")
    p.set_defaults(func=cmd_playbook)

    p = sub.add_parser("advise", help="给出本回合的操作建议")
    p.add_argument("state")
    p.add_argument("--augments", nargs="+", help="本回合海克斯三选一的选项")
    p.add_argument("--comp", help="指定目标阵容（名字或 id 前缀），不自动选择")
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--quotes", action="store_true", help="附攻略原文")
    p.add_argument("--json", action="store_true", help="输出 JSON（给其他程序用）")
    p.set_defaults(func=cmd_advise)

    p = sub.add_parser("play", help="跟打模式：每回合输入变化，随时要建议")
    p.add_argument("state", nargs="?", help="起始局面 JSON（不写则从 1-1 空局面开始）")
    p.add_argument("--script", help="从文件逐行读命令（回放 / 测试用）")
    p.add_argument("--llm", action="store_true", help="可以用大白话输入，由大模型翻译成命令（需要 anthropic 和 API 登录）")
    p.set_defaults(func=cmd_play)

    args = ap.parse_args(argv)
    try:
        args.func(args)
    except KeyError as e:
        sys.exit(str(e).strip("'\""))


if __name__ == "__main__":
    main()
