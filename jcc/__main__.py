"""命令行入口。

    python -m jcc odds --level 7
    python -m jcc info examples/state_3-2.json
    python -m jcc roll examples/state_3-2.json --target 安妮:3 --target 伊泽瑞尔:3 --stop 10
    python -m jcc roll examples/state_3-2.json --target 安妮:3 --sweep
目标写法：名字:星级（3 星 = 9 张），或 名字=张数。
"""

from __future__ import annotations

import argparse
import sys

from .data import SetData, load_set
from .econ import gold_to_level, interest, xp_to_next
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

    args = ap.parse_args(argv)
    try:
        args.func(args)
    except KeyError as e:
        sys.exit(str(e).strip("'\""))


if __name__ == "__main__":
    main()
