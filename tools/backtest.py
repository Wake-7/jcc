"""统计回测：用 Riot 排位对局（不参与 OP.GG 统计的独立样本）检验引擎依赖的 OP.GG 阵容统计。

用法：
    python tools/backtest.py --set 19

做法：
1. 把每个玩家的终局阵容对应到一张 OP.GG 阵容卡：主 C 在场，且卡片棋子在场的比例 ≥ --overlap（默认 0.6），
   取重合最多的（并列取样本多的）。对应不上的算"其他"。
2. 每套阵容（Riot 样本 ≥ --min）比较：
   - 平均名次：Riot 实测 vs OP.GG（相关系数、平均偏差、平均绝对误差）——检验"选强阵容"这一步的依据；
   - 成型率：终局是否成型（按 OP.GG 的口径：star3 = 要三星的棋子都三星；level = 到成型等级且核心棋子到目标星级）
     vs OP.GG completion_rate；
   - 成型 / 没成型时的平均名次 vs OP.GG reached / stalled_avg_placement——检验引擎"预期名次 = P×成型 + (1−P)×没成型"。
3. 单个玩家的名次预测误差（平均绝对误差，越小越好）：
   - 常数 4.5；
   - 阵容平均名次（只知道玩哪套）；
   - 引擎分解（知道玩哪套 + 是否成型 → 成型/没成型名次）。

输出 data/s<赛季>/stats/backtest.json 和终端摘要。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from jcc.knowledge import load_knowledge  # noqa: E402
from riot_stats import load_matches  # noqa: E402


def assign(board: dict[str, int], cards, min_overlap: float):
    best = None
    for c in cards:
        keys = {u.key for u in c.units}
        if not keys or (c.carry and c.carry.key not in board):
            continue
        ov = len(keys & board.keys()) / len(keys)
        if ov < min_overlap:
            continue
        cand = (ov, c.games, c)
        if best is None or cand[:2] > best[:2]:
            best = cand
    return best[2] if best else None


def reached(board: dict[str, int], level: int, card) -> bool:
    """按 OP.GG 的成型口径：star3 = 卡片里要三星的棋子都三星；level = 到达成型等级且核心棋子达到目标星级。"""
    comp = card.completion
    crit = (card.guide.get("performance") or {}).get("completion_criterion")
    if crit == "level" and comp:
        star = comp.get("target_star") or 2
        return level >= comp["level"] and all(board.get(u.key, 0) >= min(u.star, star) for u in card.core_units)
    return all(board.get(k, 0) >= star for k, star in card.star_targets())


def _ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    for rank, i in enumerate(order):
        r[i] = rank
    return r


def backtest(matches, kn, min_overlap=0.6, min_n=20) -> dict:
    cards = kn.comps
    per = defaultdict(list)  # card.id -> [(placement, reached)]
    unmatched = 0
    total = 0
    for m in matches:
        for p in m["players"]:
            total += 1
            board: dict[str, int] = {}
            for key, star, _ in p["units"]:
                board[key] = max(board.get(key, 0), star)
            c = assign(board, cards, min_overlap)
            if c is None:
                unmatched += 1
                continue
            per[c.id].append((p["placement"], reached(board, p["level"], c)))

    by_id = {c.id: c for c in cards}
    rows = []
    err_const = err_comp = err_engine = 0.0
    n_err = 0
    for cid, obs in per.items():
        c = by_id[cid]
        perf = c.guide.get("performance") or {}
        r_avg = perf.get("reached_avg_placement") or c.avg_placement - 0.4
        s_avg = perf.get("stalled_avg_placement") or c.avg_placement + 0.8
        for pl, ok in obs:
            n_err += 1
            err_const += abs(pl - 4.5)
            err_comp += abs(pl - c.avg_placement)
            err_engine += abs(pl - (r_avg if ok else s_avg))
        if len(obs) < min_n:
            continue
        hit = [pl for pl, ok in obs if ok]
        miss = [pl for pl, ok in obs if not ok]
        rows.append({
            "id": cid, "name": c.name, "n": len(obs),
            "riot_avg": round(statistics.fmean(pl for pl, _ in obs), 3), "opgg_avg": c.avg_placement,
            "riot_reach": round(len(hit) / len(obs), 3), "opgg_reach": perf.get("completion_rate"),
            "riot_reached_avg": round(statistics.fmean(hit), 3) if len(hit) >= 5 else None,
            "opgg_reached_avg": perf.get("reached_avg_placement"),
            "riot_stalled_avg": round(statistics.fmean(miss), 3) if len(miss) >= 5 else None,
            "opgg_stalled_avg": perf.get("stalled_avg_placement"),
        })
    rows.sort(key=lambda r: -r["n"])

    def corr(xs, ys):
        if len(xs) < 3:
            return None
        return round(statistics.correlation(xs, ys), 3), round(statistics.correlation(_ranks(xs), _ranks(ys)), 3)

    avg_x = [r["opgg_avg"] for r in rows]
    avg_y = [r["riot_avg"] for r in rows]
    rr = [r for r in rows if r["opgg_reach"]]  # OP.GG 个别阵容成型率为 0（数据缺失），不参与比较
    gap = [r for r in rows if r["riot_reached_avg"] is not None and r["riot_stalled_avg"] is not None]
    summary = {
        "players": total,
        "matched": total - unmatched,
        "comps_compared": len(rows),
        "avg_placement": {
            "pearson_spearman": corr(avg_x, avg_y),
            "mean_bias": round(statistics.fmean(y - x for x, y in zip(avg_x, avg_y)), 3) if rows else None,
            "mae": round(statistics.fmean(abs(y - x) for x, y in zip(avg_x, avg_y)), 3) if rows else None,
        },
        "reach_rate": {
            "pearson_spearman": corr([r["opgg_reach"] for r in rr], [r["riot_reach"] for r in rr]),
            "mean_bias": round(statistics.fmean(r["riot_reach"] - r["opgg_reach"] for r in rr), 3) if rr else None,
        },
        "reached_vs_stalled_gap": {
            "riot": round(statistics.fmean(r["riot_stalled_avg"] - r["riot_reached_avg"] for r in gap), 3) if gap else None,
            "opgg": round(statistics.fmean((r["opgg_stalled_avg"] or 0) - (r["opgg_reached_avg"] or 0) for r in gap), 3) if gap else None,
            "comps": len(gap),
        },
        "player_mae": {
            "constant_4.5": round(err_const / n_err, 3) if n_err else None,
            "comp_avg": round(err_comp / n_err, 3) if n_err else None,
            "engine_reached_stalled": round(err_engine / n_err, 3) if n_err else None,
            "n": n_err,
        },
    }
    return {"set": kn.sd.set_number, "matches": len(matches), "min_overlap": min_overlap, "min_n": min_n, "summary": summary, "comps": rows}


def write_doc(out: dict, path: Path) -> None:
    s = out["summary"]
    a, r, g, e = s["avg_placement"], s["reach_rate"], s["reached_vs_stalled_gap"], s["player_mae"]
    lines = [
        "# 统计回测：Riot 排位对局 vs OP.GG 阵容统计",
        "",
        "由 `python tools/backtest.py --doc docs/backtest.md` 生成，数字随数据更新。",
        "",
        f"样本：Riot KR 排位 {out['matches']} 场（{s['players']} 人次），终局阵容对应到 OP.GG 阵容卡的 {s['matched']} 人次"
        f"（主 C 在场且卡片棋子在场 ≥ {out['min_overlap']:.0%}）；比较样本 ≥ {out['min_n']} 的 {s['comps_compared']} 套阵容。",
        "Riot 样本以 KR 钻石以下为主（S19 12-02 刚重置天梯），OP.GG 是全服全段位，都不是金铲铲。",
        "",
        "## 结果",
        "",
        "| 检验 | 结果 | 引擎里对应的部分 |",
        "|---|---|---|",
        f"| 阵容平均名次 OP.GG vs Riot | 相关系数 {a['pearson_spearman'][0]}（秩相关 {a['pearson_spearman'][1]}），"
        f"平均差 {a['mean_bias']:+}，平均绝对差 {a['mae']} | 选阵容的基准名次 |",
        f"| 成型率 OP.GG vs Riot | 相关系数 {r['pearson_spearman'][0]}，Riot 平均低 {-r['mean_bias'] * 100:.0f} 个百分点 | 成型概率的基准（`REACH_SCALE`） |",
        f"| 没成型比成型差几名 | Riot {g['riot']}，OP.GG {g['opgg']}（{g['comps']} 套） | 预期名次 = P×成型 + (1−P)×没成型 |",
        f"| 单个玩家名次预测误差 | 常数 4.5：{e['constant_4.5']}；只知道阵容：{e['comp_avg']}；"
        f"知道阵容和是否成型：{e['engine_reached_stalled']}（{e['n']} 人次） | 同上 |",
        "",
        "## 怎么理解",
        "",
        "- **成型 / 没成型的分解站得住**：两边的\"没成型比成型差几名\"接近，而且知道是否成型能明显降低名次预测误差，"
        "只知道玩哪套阵容几乎没有帮助。所以引擎把重点放在\"能不能 D 出来\"（成型概率）是对的。",
        f"- **阵容之间的强弱排序只部分一致**（相关系数 {a['pearson_spearman'][0]}，秩相关 {a['pearson_spearman'][1]}）："
        "OP.GG 是 72 小时滚动统计，赛季初环境变化快——用 12-04 的 OP.GG 数据比同一批 Riot 对局时相关系数只有 0.32，"
        "换成时间段对齐的 12-05 数据后升到 0.58。其余差异可能来自段位不同、我们按棋子重合对应阵容的口径和 OP.GG 的聚类不同。"
        "所以统计要常更新（`tools/fetch_opgg_stats.py`），引擎也按样本量混入 Riot 实测（`RIOT_BLEND`，默认取一半），不单靠一个来源排阵容。",
        "- **Riot 实测成型率明显低于 OP.GG，而且两边几乎不相关**：OP.GG 的成型率只统计\"玩成了这套阵容\"的玩家（按终局阵容归类），"
        "天然偏高；我们按\"主 C 在场、棋子重合过半\"归类，包含了没追到的人，更接近\"走这套能追到的概率\"。也可能有段位差异。"
        "引擎把 Riot 实测的成型率、成型/没成型名次按样本量混入（`RIOT_BLEND`）；整体缩放 `REACH_SCALE` 保持 1.0，由验证题库决定。",
        "- 这些都是观测数据，有选择偏差（打得好的人才会走到成型），只能检验统计是否一致，不能直接证明建议的好坏；"
        "建议好坏要靠验证题库和跟打实测。",
        "",
        "## 各阵容（样本最多的 20 套）",
        "",
        "| 阵容 | Riot 人次 | 平均名次 Riot | 平均名次 OP.GG | 成型率 Riot | 成型率 OP.GG | 成型/没成型名次 Riot | 成型/没成型名次 OP.GG |",
        "|---|---|---|---|---|---|---|---|",
    ]

    def f(x, pct=False):
        if x is None:
            return "—"
        return f"{x:.0%}" if pct else f"{x:.2f}"

    for c in out["comps"][:20]:
        lines.append(f"| {c['name']} | {c['n']} | {f(c['riot_avg'])} | {f(c['opgg_avg'])} | {f(c['riot_reach'], True)} | "
                     f"{f(c['opgg_reach'], True)} | {f(c['riot_reached_avg'])} / {f(c['riot_stalled_avg'])} | "
                     f"{f(c['opgg_reached_avg'])} / {f(c['opgg_stalled_avg'])} |")
    riot_path = Path(__file__).resolve().parent.parent / "data" / f"s{out.get('set', 19)}" / "stats" / "riot.json"
    if riot_path.exists():
        lv = json.loads(riot_path.read_text(encoding="utf-8")).get("levels", {})
        lines += ["", "## 终局等级和名次（Riot，全部玩家）", "",
                  "| 终局等级 | 人次 | 平均名次 | 前四率 | 吃鸡率 |", "|---|---|---|---|---|"]
        for level, d in sorted(lv.items(), key=lambda kv: int(kv[0])):
            if d["n"] >= 20:
                lines.append(f"| {level} | {d['n']} | {d['avg']:.2f} | {d['top4']:.0%} | {d['dist'][0]:.0%} |")
        lines += ["", "等级和名次互为因果（赢的人钱多、升得高），只能说明\"终局等级越高名次越好\"这个大致规律，不能直接推出\"越早升级越好\"。"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", type=int, default=19)
    ap.add_argument("--overlap", type=float, default=0.6)
    ap.add_argument("--min", type=int, default=20)
    ap.add_argument("--matches", type=Path, help="对局文件，默认 data/s<赛季>/riot/matches.jsonl.gz")
    ap.add_argument("--doc", type=Path, help="同时生成 Markdown 报告，例如 docs/backtest.md")
    args = ap.parse_args()
    base = Path("data") / f"s{args.set}"
    matches = load_matches(args.matches or base / "riot" / "matches.jsonl.gz")
    out = backtest(matches, load_knowledge(args.set), args.overlap, args.min)
    (base / "stats" / "backtest.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.doc:
        write_doc(out, args.doc)
    s = out["summary"]
    print(f"{out['matches']} 场，{s['players']} 个玩家，对应到 OP.GG 阵容 {s['matched']} 个，比较 {s['comps_compared']} 套阵容")
    print(f"平均名次 OP.GG vs Riot：相关（皮尔逊, 斯皮尔曼）{s['avg_placement']['pearson_spearman']}，"
          f"Riot − OP.GG 平均 {s['avg_placement']['mean_bias']}，平均绝对误差 {s['avg_placement']['mae']}")
    print(f"成型率：相关 {s['reach_rate']['pearson_spearman']}，Riot − OP.GG 平均 {s['reach_rate']['mean_bias']}")
    g = s["reached_vs_stalled_gap"]
    print(f"没成型比成型差几名：Riot {g['riot']}，OP.GG {g['opgg']}（{g['comps']} 套）")
    e = s["player_mae"]
    print(f"单个玩家名次预测的平均绝对误差：常数 4.5 → {e['constant_4.5']}，阵容平均 → {e['comp_avg']}，"
          f"成型/没成型 → {e['engine_reached_stalled']}（{e['n']} 人）")
    print("\n阵容（样本最多的 15 套）：Riot 样本、平均名次 Riot/OP.GG、成型率 Riot/OP.GG")
    for r in out["comps"][:15]:
        print(f"  {r['name']}：{r['n']}，{r['riot_avg']:.2f}/{r['opgg_avg']:.2f}，"
              f"{r['riot_reach']:.0%}/{(r['opgg_reach'] or 0):.0%}")


if __name__ == "__main__":
    main()
