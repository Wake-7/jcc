"""跟打模式：实战中每回合只输入变化，局面在回合之间保留，随时要建议。

    python -m jcc play                     # 从空局面开始（1-1）
    python -m jcc play examples/state_3-2.json

命令（棋子、装备、海克斯都可以写中文名、俗称；棋子后面可带星级，如"阿萝拉2"）：

    店 阿萝拉 牛头 - 安妮 伊泽       设置当前商店（- 表示空格）
    买 阿萝拉                         从商店买（扣钱、进备战席、三合一自动升星）
    卖 卡特琳娜                       卖掉（先卖备战席、星级低的），按规则估算返还金币
    上 阿萝拉 / 下 阿萝拉             备战席 ↔ 场上
    场 阿萝拉2 珠光护手 蓝霸符        直接放一个棋子到场上（录入现有局面用），可带装备；"备"同理放备战席
    删 阿萝拉                         直接移除（不加钱）
    金 64 / 血 52 / 级 7 10 / 连 -2   金币、血量、等级（和经验）、连胜(+)连败(-)
    散 无用大棒 女神之泪              设置散件；"散+ 拳套" 追加一件
    装 阿萝拉 珠光护手                给棋子装备（散件里有配方时自动扣掉散件）
    海 经济学家                       加一个已选的海克斯；"选 A B C" 设置本回合三选一
    敌 对手1 阿萝拉2 牛头             记录对手的棋子（用来扣卡池、判断被抢卡）
    解锁 阿利斯塔
    回合 3-2                          设置回合；"过 胜"/"过 败"/"过" 进入下一回合并自动加收入、经验、连胜连败
    建议（或 a）                      给出本回合建议
    看（或 s）                        显示当前局面
    撤（或 u）                        撤销上一条命令
    存 文件.json                      保存局面；"读 文件.json" 读取
    题 [名字]                         把当前局面存成验证题库草稿（validation/drafts/live_*.json），赛后请专家作答
    帮助（或 h）、退出（或 q）
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import re
from pathlib import Path

from .data import SetData, load_set
from .econ import round_income, xp_to_next
from .engine.common import stage_index, stage_name
from .state import GameState, Opponent, Unit

DRAFTS_DIR = Path(__file__).resolve().parent.parent / "validation" / "drafts"
BENCH_SLOTS = 9


# 英文 / 字母命令：不用切输入法就能打完一回合
ALIASES = {
    "d": "店", "shop": "店", "b": "买", "buy": "买", "x": "卖", "sell": "卖", "up": "上", "dn": "下",
    "bd": "场", "bc": "备", "del": "删", "g": "金", "hp": "血", "lv": "级", "st": "连",
    "it": "散", "it+": "散+", "eq": "装", "aug": "海", "ch": "选", "op": "敌", "ul": "解锁",
    "r": "回合", "n": "过", "save": "存", "load": "读", "case": "题",
    "u": "撤", "s": "看", "a": "建议", "a+": "详细", "why": "详细", "h": "帮助",
}


class CommandError(Exception):
    pass


def empty_state(sd: SetData) -> GameState:
    return GameState(stage="1-1", level=1, xp=0, gold=0, hp=100, set_number=sd.set_number)


class Session:
    def __init__(self, state: GameState | None = None, sd: SetData | None = None):
        self.sd = sd or load_set(state.set_number if state else 19)
        self.state = state or empty_state(self.sd)
        self.history: list[GameState] = []

    # ---------- 工具 ----------
    def _unit_token(self, tok: str) -> tuple[str, int]:
        m = re.match(r"^(.*?)(?:[:：]?([1-4])(?:星|★)?)?$", tok.strip())
        name, star = m.group(1), int(m.group(2) or 1)
        try:
            return self.sd.champion(name).key, star
        except KeyError as e:
            raise CommandError(str(e).strip("'\""))

    def _item(self, name: str) -> str:
        key = self.sd.item_key(name)
        if key is None:
            hits = self.sd._item_pinyin.lookup(name)
            names = "、".join(self.sd.items[k].get("name_zh") or k for k in list(hits)[:8])
            raise CommandError(f"找不到装备：{name}" + (f"，有歧义：{names}" if hits else ""))
        return self.sd.items[key].get("name_zh") or key

    def _augment(self, name: str) -> str:
        from .knowledge import load_knowledge

        try:
            return load_knowledge(self.state.set_number).augment(name).name_zh
        except KeyError as e:
            raise CommandError(str(e).strip("'\""))

    def _name(self, key: str) -> str:
        return self.sd.champions[key].display

    def _find(self, key: str, where: str = "both", star: int | None = None) -> tuple[list[Unit], Unit] | None:
        """找一个棋子：先备战席后场上，星级低的优先。"""
        places = {"bench": [self.state.bench], "board": [self.state.board],
                  "both": [self.state.bench, self.state.board]}[where]
        for lst in places:
            cands = sorted((u for u in lst if u.key == key and (star is None or u.star == star)), key=lambda u: u.star)
            if cands:
                return lst, cands[0]
        return None

    def _merge(self) -> list[str]:
        """三个同星级的同名棋子自动合成高一星（装备合在一起，最多 3 件）。"""
        msgs = []
        changed = True
        while changed:
            changed = False
            for u in list(self.state.board + self.state.bench):
                same = [x for x in self.state.board + self.state.bench if x.key == u.key and x.star == u.star]
                if len(same) >= 3 and u.star < 4:
                    group = sorted(same, key=lambda x: (x not in self.state.board, -len(x.items)))[:3]
                    on_board = any(x in self.state.board for x in group)
                    items = [i for x in group for i in x.items]
                    for x in group:
                        (self.state.board if x in self.state.board else self.state.bench).remove(x)
                    new = Unit(u.key, u.star + 1, items[:3])
                    (self.state.board if on_board else self.state.bench).append(new)
                    msgs.append(f"{self._name(u.key)} 升到 {u.star + 1} 星" + (f"（多出的装备 {'、'.join(items[3:])} 请手动处理）" if len(items) > 3 else ""))
                    changed = True
                    break
        return msgs

    def _sell_value(self, u: Unit) -> int:
        cost = self.sd.champions[u.key].cost
        copies = self.sd.star_copies(u.star)
        return cost * copies - (1 if u.star > 1 and cost > 1 else 0)

    # ---------- 显示 ----------
    def show(self) -> str:
        st = self.state

        def units(us):
            return "、".join(f"{self._name(u.key)}{u.star}" + (f"[{'/'.join(u.items)}]" if u.items else "") for u in us) or "无"

        need = xp_to_next(self.sd, st.level, st.can_reach_11(self.sd), st.opening_event)
        lines = [
            f"{st.stage}  {st.level} 级（经验 {st.xp}/{need if need is not None else '满'}）  金币 {st.gold}  血量 {st.hp}  连胜连败 {st.streak:+d}",
            f"场上（{len(st.board)}）：{units(st.board)}",
            f"备战席（{len(st.bench)}/{BENCH_SLOTS}）：{units(st.bench)}",
            "商店：" + "  ".join(self._name(k) if k else "-" for k in st.shop) if st.shop else "商店：（未输入）",
            "散件：" + ("、".join(st.item_components) or "无") + "    海克斯：" + ("、".join(st.augments) or "无"),
        ]
        if st.augment_choices:
            lines.append("三选一：" + "、".join(st.augment_choices))
        if st.opponents:
            lines.append("对手：" + "；".join(f"{o.name} {units(o.units)}" for o in st.opponents))
        return "\n".join(lines)

    def advise(self, detail: bool = False) -> str:
        """默认只列本回合要做的操作（按做的顺序）；detail=True 时加上目标阵容、备选和每一步的理由。"""
        from .engine import advise

        st = self.state
        options, plan = advise(st)
        acts = plan.actions

        def texts(kind):
            return [a.text for a in acts if a.kind == kind]

        steps = []
        for t in texts("augment"):
            steps.append(t.replace("选海克斯【", "选海克斯：").replace("】", ""))
        buys = [t.removeprefix("买 ") for t in texts("buy")]
        if buys:
            steps.append("买 " + "、".join(buys))
        elif not any(st.shop):
            steps.append("买牌：先录商店（店 ...）才能说买哪张")
        else:
            steps.append("商店里没有要买的")
        sells = [t.removeprefix("卖 ") for t in texts("sell")]
        if sells:
            steps.append("卖 " + "、".join(sells))
        steps += texts("level") or ["不升级"]
        roll = [a.text for a in acts if a.kind == "roll"]
        steps += roll or ["不 D 牌，存钱" if any(a.kind == "save" for a in acts) else "不 D 牌"]
        steps += texts("item")
        due = sum(1 for r in ("2-1", "3-2", "4-2") if stage_index(st.stage) >= stage_index(r))
        if len(st.augments) < due and not st.augment_choices:
            steps.insert(0, "海克斯：把三选一录进来（选 A B C）才能说选哪个；已经选了的用 海 X 记录")
        lines = [f"{i}. {t}" for i, t in enumerate(steps, start=1)]
        if not detail:
            return "\n".join(lines)

        o = plan.option
        alts = [x for x in options if x.excluded is None and x is not o][:2]
        early = stage_index(st.stage) < stage_index("3-1")
        lines.append("")
        lines.append(f"参考阵容：{o.name}（{o.style_text}，统计平均名次 {o.score:.2f}）"
                     + (f"；备选 " + "、".join(f"{x.name} {x.score:.2f}" for x in alts) if alts else "")
                     + ("。前期只作参考，按拿到的牌和装备再定" if early else ""))
        lines.append("理由：")
        for a in acts:
            lines.append(f"- {a.text}" + (f" —— {a.detail}" if a.detail else ""))
        return "\n".join(lines)

    # ---------- 命令 ----------
    def execute(self, line: str) -> str:
        parts = line.strip().split()
        if not parts:
            return ""
        cmd, args = ALIASES.get(parts[0].lower(), parts[0]), parts[1:]
        if cmd in ("撤", "u"):
            if not self.history:
                return "没有可以撤销的操作"
            self.state = self.history.pop()
            return "已撤销\n" + self.show()
        if cmd in ("看", "s"):
            return self.show()
        if cmd in ("建议", "a", "详细"):
            return self.advise(detail=cmd == "详细" or bool(args) and args[0] in ("详细", "+", "why"))
        if cmd in ("帮助", "h"):
            return __doc__.split("命令", 1)[1]
        before = copy.deepcopy(self.state)
        try:
            out = self._run(cmd, args)
        except CommandError as e:
            self.state = before
            return f"✗ {e}"
        self.history.append(before)
        return out

    def _run(self, cmd: str, args: list[str]) -> str:
        st, sd = self.state, self.sd

        def need(n: int, usage: str) -> None:
            if len(args) < n:
                raise CommandError(f"用法：{usage}")

        if cmd in ("店", "shop"):
            st.shop = [None if a in ("-", "空") else self._unit_token(a)[0] for a in args][:5]
            return "商店：" + "  ".join(self._name(k) if k else "-" for k in st.shop)
        if cmd in ("买", "b"):
            need(1, "买 棋子")
            msgs = []
            for tok in args:
                key, _ = self._unit_token(tok)
                cost = sd.champions[key].cost
                if st.gold < cost:
                    raise CommandError(f"金币不够：{self._name(key)} 要 {cost}，只有 {st.gold}")
                if key in st.shop:
                    st.shop[st.shop.index(key)] = None
                else:
                    msgs.append(f"（商店里没有 {self._name(key)}，照买）")
                merges = sum(1 for u in st.board + st.bench if u.key == key and u.star == 1) >= 2
                if len(st.bench) >= BENCH_SLOTS and not merges:
                    raise CommandError("备战席满了，先卖或上场")
                st.gold -= cost
                st.bench.append(Unit(key, 1))
                msgs.append(f"买 {self._name(key)}（-{cost}，剩 {st.gold}）")
                msgs += self._merge()
            return "\n".join(msgs)
        if cmd in ("卖", "sell"):
            need(1, "卖 棋子[星级]")
            msgs = []
            for tok in args:
                key, star = self._unit_token(tok)
                found = self._find(key, star=star if re.search(r"[1-4]", tok) else None)
                if not found:
                    raise CommandError(f"没有 {self._name(key)}")
                lst, u = found
                lst.remove(u)
                v = self._sell_value(u)
                st.gold += v
                comps = [i for i in u.items if (sd.items.get(sd.item_key(i) or "", {}).get("category") == "component")]
                st.item_components += comps
                msgs.append(f"卖 {self._name(key)}{u.star}星（+{v}，剩 {st.gold}）"
                            + (f"，装备 {'、'.join(u.items)} 回到备战席，请用 散+ 记录合成装备" if u.items and not comps else ""))
            return "\n".join(msgs)
        if cmd in ("上", "下"):
            need(1, f"{cmd} 棋子")
            src, dst = (st.bench, st.board) if cmd == "上" else (st.board, st.bench)
            key, star = self._unit_token(args[0])
            found = self._find(key, "bench" if cmd == "上" else "board", star if re.search(r"[1-4]", args[0]) else None)
            if not found:
                raise CommandError(f"{'备战席' if cmd == '上' else '场上'}没有 {self._name(key)}")
            src.remove(found[1])
            dst.append(found[1])
            return f"{cmd}场 {self._name(key)}{found[1].star}星（场上 {len(st.board)} 个）"
        if cmd in ("场", "备"):
            need(1, f"{cmd} 棋子[星级] [装备...]")
            key, star = self._unit_token(args[0])
            u = Unit(key, star, [self._item(i) for i in args[1:]])
            (st.board if cmd == "场" else st.bench).append(u)
            return f"{'场上' if cmd == '场' else '备战席'} + {self._name(key)}{star}星" + "".join("\n" + m for m in self._merge())
        if cmd == "删":
            need(1, "删 棋子[星级]")
            key, star = self._unit_token(args[0])
            found = self._find(key, star=star if re.search(r"[1-4]", args[0]) else None)
            if not found:
                raise CommandError(f"没有 {self._name(key)}")
            found[0].remove(found[1])
            return f"移除 {self._name(key)}{found[1].star}星"
        if cmd in ("金", "g"):
            need(1, "金 数字")
            st.gold = int(args[0])
            return f"金币 {st.gold}"
        if cmd in ("血", "hp"):
            need(1, "血 数字")
            st.hp = int(args[0])
            return f"血量 {st.hp}"
        if cmd in ("级", "lv"):
            need(1, "级 等级 [经验]")
            st.level = int(args[0])
            st.xp = int(args[1]) if len(args) > 1 else 0
            return f"{st.level} 级，经验 {st.xp}"
        if cmd in ("连",):
            need(1, "连 数字（连胜为正，连败为负）")
            st.streak = int(args[0])
            return f"连胜连败 {st.streak:+d}"
        if cmd in ("散",):
            st.item_components = [self._item(a) for a in args]
            return "散件：" + ("、".join(st.item_components) or "无")
        if cmd in ("散+",):
            need(1, "散+ 散件")
            st.item_components += [self._item(a) for a in args]
            return "散件：" + "、".join(st.item_components)
        if cmd in ("装",):
            need(2, "装 棋子 装备")
            key, star = self._unit_token(args[0])
            found = self._find(key, "board", star if re.search(r"[1-4]", args[0]) else None) or self._find(key)
            if not found:
                raise CommandError(f"没有 {self._name(key)}")
            u = found[1]
            msgs = []
            for name in args[1:]:
                item = self._item(name)
                if len(u.items) >= 3:
                    raise CommandError(f"{self._name(key)} 已经有 3 件装备")
                ikey = sd.item_key(item)
                recipe = sd.items.get(ikey, {}).get("recipe") or []
                pool = [sd.item_key(c) for c in st.item_components]
                if ikey in pool:  # 直接给散件
                    st.item_components.pop(pool.index(ikey))
                elif len(recipe) == 2 and all(pool.count(x) >= recipe.count(x) for x in recipe):
                    for x in recipe:
                        i = pool.index(x)
                        pool.pop(i)
                        st.item_components.pop(i)
                    msgs.append(f"（用散件合成 {item}）")
                elif recipe:
                    msgs.append(f"（散件里没有 {item} 的配方，只记录装备，散件请用 散 修正）")
                u.items.append(item)
                msgs.append(f"{self._name(key)} 装备 {item}")
            return "\n".join(msgs)
        if cmd in ("海",):
            need(1, "海 海克斯")
            st.augments.append(self._augment(" ".join(args)))
            st.augment_choices = []
            return "海克斯：" + "、".join(st.augments)
        if cmd in ("选",):
            st.augment_choices = [self._augment(a) for a in args]
            return "三选一：" + "、".join(st.augment_choices) + "（输入 建议 看选哪个，选好后用 海 记录）"
        if cmd in ("敌",):
            need(1, "敌 名字 棋子... （只写名字表示清空这个对手）")
            name, toks = args[0], args[1:]
            st.opponents = [o for o in st.opponents if o.name != name]
            if toks:
                st.opponents.append(Opponent(name, None, [Unit(*self._unit_token(t)) for t in toks]))
            return "对手：" + "；".join(f"{o.name} {len(o.units)} 个棋子" for o in st.opponents)
        if cmd in ("解锁",):
            need(1, "解锁 棋子")
            for t in args:
                st.unlocked.add(self._unit_token(t)[0])
            return "已解锁：" + "、".join(self._name(k) for k in st.unlocked)
        if cmd in ("回合", "r"):
            need(1, "回合 3-2")
            stage_index(args[0])
            st.stage = args[0]
            return f"回合 {st.stage}"
        if cmd in ("过", "n"):
            won = None if not args else args[0].lower() in ("胜", "赢", "w", "win")
            if args and not won and args[0].lower() not in ("败", "输", "l", "lose"):
                raise CommandError("用法：过 [胜|败]")
            msgs = []
            if won is not None:
                st.streak = (max(st.streak, 0) + 1) if won else (min(st.streak, 0) - 1)
            income = round_income(sd, st.gold, st.stage, st.streak, bool(won))
            st.gold += income
            st.stage = stage_name(stage_index(st.stage) + 1)
            st.xp += sd.rules["passive_xp_per_round"]
            nxt = xp_to_next(sd, st.level, st.can_reach_11(sd), st.opening_event)
            while nxt and st.xp >= nxt:
                st.xp -= nxt
                st.level += 1
                msgs.append(f"升到 {st.level} 级")
                nxt = xp_to_next(sd, st.level, st.can_reach_11(sd), st.opening_event)
            st.shop = []
            st.augment_choices = []
            msgs.insert(0, f"进入 {st.stage}：收入 +{income}（估算，不含战利品和海克斯收入，有出入请用 金 修正），金币 {st.gold}")
            return "\n".join(msgs + ["请输入新商店：店 ..."])
        if cmd == "存":
            need(1, "存 文件.json")
            Path(args[0]).write_text(json.dumps(st.to_dict(sd), ensure_ascii=False, indent=1), encoding="utf-8")
            return f"已保存到 {args[0]}"
        if cmd == "读":
            need(1, "读 文件.json")
            self.state = GameState.load(args[0], sd)
            return self.show()
        if cmd == "题":
            name = args[0] if args else dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            DRAFTS_DIR.mkdir(parents=True, exist_ok=True)
            path = DRAFTS_DIR / f"live_{name}_{st.stage}.json"
            d = {"id": path.stem, "source": f"跟打记录 {dt.date.today().isoformat()} {st.stage}：请专家独立作答，填写 expect 后移到 validation/cases/",
                 "state": st.to_dict(sd), "expect": {}}
            path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            return f"已存为题目草稿：{path}"
        raise CommandError(f"不认识的命令：{cmd}（输入 帮助 查看命令）")


def repl(session: Session, script: list[str] | None = None, translator=None) -> None:
    """translator：自然语言翻译器（jcc.nl.Translator），有它时不是命令的话交给大模型。"""
    print("跟打模式（输入 帮助 查看命令，退出 用 q）" + ("；也可以直接用大白话描述，大模型会翻译成命令" if translator else ""))
    print(session.show())
    lines = iter(script) if script is not None else None
    while True:
        try:
            line = next(lines) if lines is not None else input("jcc> ")
        except (EOFError, StopIteration):
            break
        if lines is not None:
            print(f"jcc> {line}")
        if line.strip() in ("退出", "q"):
            break
        if translator is not None:
            from .nl import is_command

            if not is_command(line):
                print(_llm(translator, line))
                continue
            out = session.execute(line)
            if out.startswith("✗"):  # 命令写错：连同报错交给大模型改
                print(out)
                print(_llm(translator, f"{line}\n（直接执行报错：{out}）"))
                continue
        else:
            out = session.execute(line)
        if out:
            print(out)


def _llm(translator, text: str) -> str:
    try:
        return translator.handle(text)
    except Exception as e:  # 网络、密钥等问题不能让跟打中断
        return f"✗ 大模型调用失败（{type(e).__name__}: {e}），请直接输入命令"
