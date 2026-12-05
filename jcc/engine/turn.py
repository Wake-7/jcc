"""给定目标阵容，决定这一回合怎么做：升级、D 牌、存钱、买卖哪些牌、合什么装备、选哪个海克斯。

优先按运营剧本（攻略抽取）的步骤走；没有剧本或剧本没写到的地方，按 OP.GG 统计的节奏时间线走。
D 牌的命中率用 jcc/rolldown.py 精确计算。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..data import SetData
from ..econ import gold_to_level, interest, xp_to_next
from ..knowledge import Knowledge
from ..playbook import Step
from ..rolldown import Target, rolldown
from ..shop import ShopModel
from ..state import GameState
from .common import hp_danger, stage_index, stage_name
from .target import CompOption

GRADE_VALUE = {"OP": 4.0, "S": 3.0, "A": 2.0, "B": 1.0, "C": 0.0, "D": -1.0}
BENCH_SLOTS = 9


@dataclass
class Action:
    kind: str  # level / roll / save / buy / sell / item / augment / note
    text: str
    detail: str = ""
    quote: str = ""  # 依据的攻略原文


@dataclass
class TurnPlan:
    option: CompOption
    actions: list[Action] = field(default_factory=list)

    def add(self, kind: str, text: str, detail: str = "", quote: str = "") -> None:
        self.actions.append(Action(kind, text, detail, quote))


# ---------- 剧本步骤的判断 ----------
def _goal_met(sd: SetData, state: GameState, key: str, star: int) -> bool:
    return state.owned_copies(sd, key) >= sd.star_copies(star)


def _after_ok(sd: SetData, state: GameState, step: Step) -> bool:
    if not step.after:
        return True
    hits = [_goal_met(sd, state, g.unit, g.star) for g in step.after]
    return any(hits) if step.any else all(hits)


def _until_met(sd: SetData, state: GameState, step: Step) -> bool:
    if step.until:
        hits = [_goal_met(sd, state, g.unit, g.star) for g in step.until]
        return any(hits) if step.any else all(hits)
    if step.board_star:
        return bool(state.board) and all(u.star >= step.board_star for u in state.board)
    return False


def _effective_at(step: Step, opt: CompOption) -> int | None:
    """步骤什么时候做：剧本写了回合就用它；没写但有等级的，用 OP.GG 时间线里这套阵容到达该等级的回合。"""
    if step.at:
        return stage_index(step.at)
    if step.level:
        for t in opt.card.timeline:
            if t.get("stage") and t["level"] >= step.level:
                return stage_index(t["stage"])
    return None


def _complete(sd: SetData, state: GameState, step: Step) -> bool:
    if step.rolls and step.by:
        return stage_index(state.stage) > stage_index(step.by)  # 固定次数的刷新（解锁任务）过了期限就算过去了
    if step.do == "level":
        return bool(step.level) and state.level >= step.level
    if step.do in ("roll", "slow_roll"):
        if step.until or step.board_star:
            return _until_met(sd, state, step)
        return bool(step.level) and state.level > step.level
    # save / no_roll：到了更高等级就算过去了
    return bool(step.level) and state.level > step.level


def _active_steps(sd: SetData, state: GameState, opt: CompOption, plan: "TurnPlan | None" = None) -> list[Step]:
    """按剧本顺序找到当前该做的步骤。

    剧本步骤是有先后的：跳过已完成的；带文字条件的步骤（"血量不健康时……"）作为提示，不挡后面的步骤；
    遇到第一个没完成、也没带条件的步骤就停下——它到时间了就是当前步骤，没到时间就先运营存钱。
    同一回合的连续步骤（如 3-1 升 6 和 3-1 D 牌）一起返回。
    """
    pb = opt.playbook
    if pb is None:
        return []
    now = stage_index(state.stage)
    out: list[Step] = []
    for s in pb.steps:
        if s.phase == "early" and now >= stage_index("3-1"):
            continue
        if _complete(sd, state, s):
            continue
        if s.condition:
            at = _effective_at(s, opt)
            if (at is None or at <= now) and _after_ok(sd, state, s):
                out.append(s)
            continue
        at = _effective_at(s, opt)
        due = (at is None or at <= now) and _after_ok(sd, state, s)
        if not due:
            break
        if out and any(not x.condition for x in out):
            prev = next(x for x in out if not x.condition)
            if _effective_at(prev, opt) != at:
                break
        out.append(s)
    return out


def _next_step(sd: SetData, state: GameState, opt: CompOption, active: list[Step]) -> tuple[Step, int | None] | None:
    """剧本里还没到时间的下一个步骤（用于提示"接下来"）。"""
    pb = opt.playbook
    if pb is None:
        return None
    now = stage_index(state.stage)
    for s in pb.steps:
        if s in active or (s.phase == "early" and now >= stage_index("3-1")) or _complete(sd, state, s):
            continue
        at = _effective_at(s, opt)
        if at is not None and at <= now and _after_ok(sd, state, s):
            continue
        return s, at
    return None


def _timeline_level(opt: CompOption, now: int) -> int | None:
    """OP.GG 时间线：这套阵容的玩家在当前回合通常是几级。"""
    best = None
    for t in opt.card.timeline:
        if t.get("stage") and stage_index(t["stage"]) <= now:
            best = max(best or 0, t["level"])
    return best


# ---------- 各项决策 ----------
def _decide_level(sd: SetData, state: GameState, opt: CompOption, steps: list[Step], plan: TurnPlan) -> int:
    """返回升级后的等级，并写入建议。"""
    now = stage_index(state.stage)
    target, why, quote = None, "", ""
    for s in steps:
        # D 牌步骤要求的等级比现在高：先升级（速 8 的"4-1 大 D"没写等级时按 8 级）
        if s.do in ("roll", "slow_roll") and not s.condition:
            need = s.level or (opt.roll_level if opt.style != "reroll" else None)
            if need and need > state.level:
                target, why, quote = need, f"剧本：{need} 级 D 牌，先升级", s.quote
                break
        if s.do == "level":
            lv = s.level or min(state.level + 1, opt.card.final_level)
            if s.condition:
                plan.add("note", f"剧本：{s.describe(sd)}", quote=s.quote)
                continue
            target, why, quote = lv, "剧本", s.quote
            break
    tl = _timeline_level(opt, now)
    if target is None and tl and tl > state.level:
        target, why = tl, "统计时间线"
    if not target or target <= state.level:
        return state.level
    try:
        cost = gold_to_level(sd, state.level, state.xp, target, state.can_reach_11(sd), state.opening_event)
    except ValueError:
        return state.level
    if cost <= state.gold:
        plan.add("level", f"升到 {target} 级", f"买经验 {cost} 金币（依据：{why}）", quote)
        return target
    # 钱不够一次升到位，至少升一级
    nxt = xp_to_next(sd, state.level, state.can_reach_11(sd), state.opening_event)
    plan.add("note", f"{why}建议现在 {target} 级，金币不够（需要 {cost}），先存钱", "", quote)
    return state.level


def _roll_targets(sd: SetData, state: GameState, opt: CompOption, step: Step | None) -> list[Target]:
    goals = []
    if step is not None and step.until:
        goals = [(g.unit, g.star) for g in step.until]
        if step.any:
            goals = [max(goals, key=lambda x: state.owned_copies(sd, x[0]))]
    elif step is not None and step.board_star:
        comp_units = {u.key for u in opt.card.units}
        goals = [(u.key, step.board_star) for u in state.board if u.star < step.board_star and u.key in comp_units]
    else:
        goals = [(g.key, g.star) for g in opt.goals]
    out, seen = [], set()
    for key, star in goals:
        if key in seen:
            continue
        seen.add(key)
        t = Target(key, sd.star_copies(star), state.owned_copies(sd, key))
        if t.need > 0:
            out.append(t)
    return out[:3]


def _decide_roll(sd: SetData, state: GameState, opt: CompOption, level: int, gold: int, steps: list[Step], plan: TurnPlan,
                 goal_buy_cost: int = 0) -> int:
    """返回 D 牌后的预期金币。gold 不含买商店里目标棋子的钱（D 牌计算会自己买），goal_buy_cost 是这部分花费。"""
    now = stage_index(state.stage)
    danger = hp_danger(state.stage, state.hp)
    fixed = next((s for s in steps if s.do == "roll" and s.rolls), None)
    if fixed is not None:
        # 固定刷新次数（如"2 阶段选秀前 D 4 次解锁萨勒芬妮"）：不是为了找牌，按次数刷
        cost = fixed.rolls * sd.rules["reroll_cost"]
        steps = [s for s in steps if s is not fixed]
        if fixed.condition:
            plan.add("note", f"剧本：{fixed.describe(sd)}", quote=fixed.quote)
        elif gold - goal_buy_cost >= cost:
            plan.add("roll", f"刷新 {fixed.rolls} 次", f"剧本：{fixed.describe(sd)}，花 {cost} 金币（为了解锁任务，不是找牌）",
                     fixed.quote)
            gold -= cost
        else:
            plan.add("note", f"{fixed.by or '近期'} 之前刷新 {fixed.rolls} 次（剧本里的解锁任务，不是找牌），先留出 {cost} 金币",
                     f"剧本：{fixed.describe(sd)}",
                     fixed.quote)
    step = next((s for s in steps if s.do in ("roll", "slow_roll", "no_roll", "save")), None)
    if step is not None and step.do in ("roll", "slow_roll"):
        need = step.level or (opt.roll_level if opt.style != "reroll" else None)
        if need and level < need:
            step = None

    stop, why, quote = None, "", ""
    if step is not None and step.do in ("no_roll", "save"):
        plan.add("save", "不 D 牌，存钱", f"剧本：{step.describe(sd)}", step.quote)
        return gold
    if step is not None and step.do == "roll":
        if step.condition and not danger:
            plan.add("note", f"剧本：{step.describe(sd)}", quote=step.quote)
            step = None
        else:
            stop, why, quote = 0, "剧本：大 D", step.quote
    if stop is None and step is not None and step.do == "slow_roll":
        stop, why, quote = step.keep_gold if step.keep_gold is not None else 50, "剧本：慢 D", step.quote
    if stop is None and opt.style == "reroll" and level >= opt.roll_level and now >= stage_index("3-1"):
        stop, why = 50, f"{opt.roll_level} 级追三星阵容慢 D"
    if danger:
        stop, why = (0 if stop is None else min(stop, 10)), f"血量 {state.hp} 偏低，D 牌稳血"
    if stop is None or gold - sd.rules["reroll_cost"] < stop:
        gold -= goal_buy_cost
        nxt = (gold // 10 + 1) * 10
        if gold < 50:
            plan.add("save", "存钱", f"下一个利息档 {nxt} 金币，现在利息 {interest(sd, gold)}")
        else:
            plan.add("save", "存钱", "已满 50 利息")
        return gold

    targets = _roll_targets(sd, state, opt, step)
    if not targets:
        plan.add("roll", f"D 牌到 {stop} 金币为止", why + "：补场上质量", quote)
        return stop
    shop = ShopModel.build(sd, level, state.remaining_pool(sd), state.unlocked_keys() | {t.key for t in targets})
    res = rolldown(shop, gold, targets, stop_gold=stop, current_shop=state.shop)
    if res.p_all < 0.15 and not danger and stop == 0:
        # 钱太少，现在 D 基本追不到：先存钱，下回合收入到手再 D（商店里的目标照买）
        names = "、".join(sd.champions[t.key].display for t in targets)
        plan.add("save", "先不 D，下回合再大 D",
                 f"现在只有 {gold - goal_buy_cost} 金币可用，追到 {names} 的概率只有 {res.p_all * 100:.0f}%", quote)
        return gold - goal_buy_cost
    names = "、".join(f"{sd.champions[t.key].display}{_star_of(sd, t.want)}星" for t in targets)
    if stop > 0 and res.p_all < 0.15 and not danger:
        # 慢 D 本来就要分几轮追：说这一轮能买到几张，而不是"这一轮全部追到"的概率
        got = "、".join(f"{sd.champions[t.key].display} {c:.1f} 张" for t, c in zip(targets, res.expected_copies))
        detail = (f"{why}：只花超过 {stop} 金币的部分，这一轮预计刷新 {res.expected_rolls:.1f} 次，买到 {got}；"
                  f"{names} 要多轮慢 D 才能追齐")
    elif danger and res.p_all < 0.15:
        # 血量危险时 D 牌主要是给场上其他棋子升星、补强保血，目标星级这轮多半追不到：说清楚预期
        got = "、".join(f"{sd.champions[t.key].display} {c:.1f} 张" for t, c in zip(targets, res.expected_copies))
        detail = (f"{why}：主要给场上其他棋子升星、补强；{names} 这轮追到的概率只有 {res.p_all * 100:.0f}%，"
                  f"预计买到 {got}，预计刷新 {res.expected_rolls:.1f} 次")
    else:
        detail = (f"{why}；追到 {names} 的概率 {res.p_all * 100:.0f}%，预计刷新 {res.expected_rolls:.1f} 次，"
                  f"剩 {res.expected_gold_left:.0f} 金币")
        if len(targets) > 1:
            detail += "（分别 " + "、".join(f"{p * 100:.0f}%" for p in res.p_each) + "）"
    plan.add("roll", f"{level} 级 D 牌，保留 {stop} 金币", detail, quote)
    return int(round(res.expected_gold_left))


def _star_of(sd: SetData, copies: int) -> int:
    for s in (3, 2, 1):
        if copies >= sd.star_copies(s):
            return s
    return 1


def _off_meta(state: GameState, opt: CompOption) -> bool:
    """5 阶段起，现有场上棋子和目标阵容重合不到一半：说明现有阵容不在统计阵容里，后期不建议硬转。"""
    if stage_index(state.stage) < stage_index("5-1") or not state.board:
        return False
    comp = {u.key for u in opt.card.units}
    board = {u.key for u in state.board}
    return len(comp & board) / max(1, min(len(comp), len(board))) < 0.5


def _decide_shop(sd: SetData, state: GameState, opt: CompOption, plan: TurnPlan) -> None:
    """当前商店买哪些、备战席卖哪些。"""
    comp_units = {u.key for u in opt.card.units}
    goal_units = {g.key for g in opt.goals}
    # 阵容需要的星级：追的目标用目标星级，其他阵容棋子用卡片星级；已经够了就不再买
    want_star = {u.key: u.star for u in opt.card.units}
    want_star.update({g.key: g.star for g in opt.goals})
    late = set(opt.playbook.late_adds) if opt.playbook else set()
    now = stage_index(state.stage)
    early = now < stage_index("3-1")
    transition = now < stage_index("4-1")  # 4 阶段前还要靠过渡阵容保血
    on_board = {u.key for u in state.board}
    off_meta = _off_meta(state, opt)
    gold = state.gold
    bought_now: dict[str, int] = {}
    for key in state.shop:
        if not key:
            continue
        c = sd.champions[key]
        have = state.owned_copies(sd, key) + bought_now.get(key, 0)
        reason = None
        enough = key in want_star and have >= sd.star_copies(want_star[key])
        if enough and key not in late:
            continue
        if key in goal_units:
            reason = "核心棋子"
        elif key in comp_units:
            reason = "阵容棋子"
        elif key in late and state.level >= 8:
            reason = "后期补充"
        elif early and have >= 1:
            reason = "凑对子过渡"
        elif transition and key in on_board and have % 3 == 2:
            reason = "场上棋子再买一张就升星，过渡保血"
        elif off_meta and key in on_board and have % 3 == 2:
            reason = "场上棋子再买一张就升星（保持现有阵容）"
        if reason and gold >= c.cost:
            gold -= c.cost
            bought_now[key] = bought_now.get(key, 0) + 1
            plan.add("buy", f"买 {c.display}", f"{reason}（已有 {have} 张）")
    keep = comp_units | late | (on_board if off_meta else set())
    bench_full = len(state.bench) >= BENCH_SLOTS
    for u in state.bench:
        if u.key in keep:
            continue
        if (transition and u.key in on_board) and not bench_full:
            continue  # 场上同名棋子的备用张，过渡期先留着
        if not early or bench_full:
            plan.add("sell", f"卖 {sd.champions[u.key].display}{u.star}星", "不在目标阵容里" + ("，备战席已满" if bench_full else ""))


def _riot_detail(kn: Knowledge, unit: str, item: str) -> str:
    d = (kn.riot.get("unit_items", {}).get(unit) or {}).get(item)
    if not d or d["n"] < 30:
        return ""
    better = "好" if d["delta"] < 0 else "差"
    return f"；Riot 排位 {d['n']} 次带它，平均名次 {d['avg']:.2f}（比不带{better} {abs(d['delta']):.2f}）"


def _decide_items(sd: SetData, kn: Knowledge, state: GameState, opt: CompOption, plan: TurnPlan) -> None:
    comps = [sd.item_key(c) or c for c in state.item_components]
    if len(comps) < 2:
        return
    carries = [opt.goals[0].key] + [p["unit"] for p in opt.card.guide.get("item_priority") or [] if p["unit"] != opt.goals[0].key]
    early = stage_index(state.stage) < stage_index("3-1")
    pool = list(comps)
    held: dict[str, list[str]] = {}
    for u in state.board + state.bench:
        held.setdefault(u.key, []).extend(sd.item_key(i) or i for i in u.items)

    def take(key: str) -> bool:
        recipe = sd.items.get(key, {}).get("recipe") or []
        if len(recipe) == 2 and all(pool.count(x) >= recipe.count(x) for x in recipe):
            for x in recipe:
                pool.remove(x)
            return True
        return False

    for unit in carries:
        prio = opt.card.item_priority(unit)
        cands = []
        if prio:
            cands = [(it["key"], ("核心" if tier == "core" else "重要") + "装备"
                      + (f"，名次提升 {it['delta']:.2f}" if it.get("delta") else ""))
                     for tier in ("core", "important") for it in prio[tier]]
        # Riot 排位里这个棋子带了更好的普通成装：没有 OP.GG 优先级时直接用；有的话排在后面补位（要明显更好）
        # （补位只给主 C：其他棋子的"带了更好"多半是赢家顺手放的装备，不可靠）
        limit = 0.0 if not prio else (-0.1 if unit == carries[0] else float("-inf"))
        seen = {k for k, _ in cands}
        cands += [(it, "Riot 排位统计里这个棋子带它名次更好" + ("（OP.GG 推荐的合不出来时补位）" if prio else ""))
                  for it, _, shrunk in kn.unit_item_stats(unit)
                  if shrunk < limit and it not in seen and sd.items.get(it, {}).get("category") == "core"]
        for key, why in cands:
            have = held.setdefault(unit, [])
            if len(have) >= 3 or key in have:
                continue  # 装备满了，或者已经带着这件
            if take(key):
                have.append(key)
                name = sd.items[key].get("name_zh") or key
                owner = sd.champions[unit].display
                text = f"合 {name} 给 {owner}"
                if not any(u.key == unit for u in state.board + state.bench):
                    holder = _temp_holder(sd, state, unit)
                    text = f"合 {name}，先给场上的{' ' + holder if holder else '输出位'}"
                    why = f"以后给 {owner}（还没有这张牌）；" + why
                plan.add("item", text, why + _riot_detail(kn, unit, key))
    if pool and early and len(pool) >= 2:
        names = "、".join(sd.items[c].get("name_zh") or c for c in pool if c in sd.items)
        best = None
        for key, d in (kn.riot.get("items") or {}).items():
            it = sd.items.get(key, {})
            recipe = it.get("recipe") or []
            if it.get("category") != "core" or d["n"] < 50 or len(recipe) != 2:
                continue
            if all(pool.count(x) >= recipe.count(x) for x in recipe) and (best is None or d["avg"] < best[1]["avg"]):
                best = (key, d)
        if best:
            plan.add("item", f"可以先合 {sd.items[best[0]].get('name_zh') or best[0]} 过渡",
                     f"剩余散件 {names} 能合出的装备里，Riot 排位平均名次最好（{best[1]['avg']:.2f}，{best[1]['n']} 次）；"
                     "前期合出强力装备打连胜，之后再给主 C")
        else:
            plan.add("note", "剩余散件：" + names, "前期能合出强力过渡装备也可以先合，打连胜")


def _decide_augment(sd: SetData, kn: Knowledge, state: GameState, opt: CompOption, choices: list[str], plan: TurnPlan) -> None:
    unit_keys = {u.key for u in opt.card.units}
    trait_keys = {t["key"] for t in opt.card.traits}
    scored = []
    for name in choices:
        try:
            a = kn.augment(name)
        except KeyError as e:
            plan.add("note", str(e).strip("'"))
            continue
        v = GRADE_VALUE.get(a.grade or "", 1.0)
        why = [f"评级 {a.grade or '无'}"]
        if any(r["key"] == a.key for r in opt.card.requirements) or (opt.playbook and a.key in opt.playbook.open["augments"]):
            v += 3
            why.append("目标阵容的专属/核心海克斯")
        if set(a.champions) & unit_keys:
            v += 1
            why.append("关联阵容棋子")
        if set(a.traits) & trait_keys:
            v += 1
            why.append("关联阵容羁绊")
        if "经济" in a.categories and opt.style != "reroll":
            v += 0.5
            why.append("运营阵容需要经济")
        if ("刷新" in a.categories or "棋子" in a.categories) and opt.style == "reroll":
            v += 0.5
            why.append("追三星阵容需要刷新/棋子")
        scored.append((v, a, why))
    if not scored:
        return
    scored.sort(key=lambda x: -x[0])
    best = scored[0]
    others = "；".join(f"{a.name_zh} {v:.1f}" for v, a, _ in scored[1:])
    plan.add("augment", f"选海克斯【{best[1].name_zh}】", "、".join(best[2]) + (f"（其他：{others}）" if others else ""))


def _temp_holder(sd: SetData, state: GameState, carry: str) -> str | None:
    """主 C 还没拿到时，装备先给场上哪个棋子：和主 C 共享羁绊最多的（多半是同类输出位），再看星级和费用。"""
    traits = set(sd.champions[carry].traits)
    best = max(state.board, default=None,
               key=lambda u: (len(traits & set(sd.champions[u.key].traits)), u.star, sd.champions[u.key].cost))
    if best is None or not traits & set(sd.champions[best.key].traits):
        return None
    return sd.champions[best.key].display


def plan_turn(kn: Knowledge, state: GameState, opt: CompOption, augment_choices: list[str] | None = None,
              augment_pick: tuple[str, str] | None = None) -> TurnPlan:
    """augment_pick：advise() 已经按"拿了之后的最佳阵容"选好的海克斯 (名字, 理由)。"""
    sd = kn.sd
    plan = TurnPlan(opt)
    if augment_pick:
        plan.add("augment", f"选海克斯【{augment_pick[0]}】", augment_pick[1])
    elif augment_choices:
        _decide_augment(sd, kn, state, opt, augment_choices, plan)
    steps = _active_steps(sd, state, opt)
    level = _decide_level(sd, state, opt, steps, plan)
    spent = 0
    if level > state.level:
        spent = gold_to_level(sd, state.level, state.xp, level, state.can_reach_11(sd), state.opening_event)
    _decide_shop(sd, state, opt, plan)
    # 目标棋子的购买交给 D 牌计算（它会先买当前商店里的目标），这里只扣其他棋子的钱
    goal_keys = {g.key for g in opt.goals}
    bought = [k for k in state.shop if k and k not in goal_keys
              and any(a.kind == "buy" and a.text == f"买 {sd.champions[k].display}" for a in plan.actions)]
    goal_cost = sum(sd.champions[k].cost for k in state.shop if k and k in goal_keys
                    and any(a.kind == "buy" and a.text == f"买 {sd.champions[k].display}" for a in plan.actions))
    _decide_roll(sd, state, opt, level, state.gold - spent - sum(sd.champions[k].cost for k in bought), steps, plan,
                 goal_cost)
    _decide_items(sd, kn, state, opt, plan)
    off_meta = _off_meta(state, opt)
    if off_meta:
        plan.add("note", "现有阵容和统计里的阵容都对不上：后期转阵容代价大，以现有阵容升星、补强为主",
                 f"上面的买卖和 D 牌按参考阵容【{opt.name}】给出，和现有阵容冲突时以现有阵容为准")
    nxt = None if off_meta else _next_step(sd, state, opt, steps)
    if nxt:
        step, at = nxt
        # 剧本写了回合的，describe() 里已经带着回合
        when = f"{stage_name(at)} " if not step.at and at is not None and at > stage_index(state.stage) else ""
        plan.add("note", f"接下来：{when}{step.describe(sd)}", "剧本的下一步" + ("（回合按统计时间线估计）" if not step.at and at is not None else ""),
                 step.quote)
    if opt.playbook and stage_index(state.stage) < stage_index("3-1"):
        e = opt.playbook.early
        bits = [{"win": "尽量连胜", "lose": "可以连败存钱", "any": "连胜连败都行"}[e["streak"]]]
        if e["carousel"]:
            bits.append("选秀优先 " + "、".join(sd.items[c].get("name_zh") or c for c in e["carousel"]))
        plan.add("note", "前期：" + "，".join(bits), quote=e["quote"])
    return plan
