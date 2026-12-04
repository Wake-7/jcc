"""把 tools/fetch_riot.py 抓的对局汇总成统计：data/s<赛季>/stats/riot.json。

用法：
    python tools/riot_stats.py --set 19

统计内容（名次都是 1–8，越小越好；top4 是前四率）：
- units：每个棋子出场次数、平均名次、前四率，按星级拆分；
- items：每件装备（成装、纹章、神器等，挂在棋子身上的）的次数、平均名次；
- unit_items：每个棋子带某件装备时的次数、平均名次，以及和该棋子整体平均名次的差（delta，负数=更好）；
- levels：终局等级的分布和平均名次；
- traits：羁绊每个档位的次数和平均名次。

样本太少的条目不输出（--min，默认 20）。没有海克斯统计：Riot 对局接口已不提供海克斯。
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
from collections import defaultdict
from pathlib import Path


class Acc:
    __slots__ = ("n", "s", "t4")

    def __init__(self):
        self.n = self.s = self.t4 = 0

    def add(self, placement: int) -> None:
        self.n += 1
        self.s += placement
        self.t4 += placement <= 4

    @property
    def avg(self) -> float:
        return self.s / self.n

    def out(self) -> dict:
        return {"n": self.n, "avg": round(self.avg, 3), "top4": round(self.t4 / self.n, 3)}


def load_matches(path: Path) -> list[dict]:
    """抓取还在进行时文件末尾不完整：读到哪算哪。"""
    seen, out = set(), []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        try:
            for line in f:
                try:
                    m = json.loads(line)
                except json.JSONDecodeError:
                    break
                if m["id"] not in seen:
                    seen.add(m["id"])
                    out.append(m)
        except EOFError:
            pass
    return out


def aggregate(matches: list[dict], min_n: int = 20) -> dict:
    units = defaultdict(Acc)
    unit_star = defaultdict(Acc)
    items = defaultdict(Acc)
    unit_items = defaultdict(Acc)
    levels = defaultdict(Acc)
    level_dist = defaultdict(lambda: [0] * 8)
    traits = defaultdict(Acc)
    for m in matches:
        for p in m["players"]:
            pl = p["placement"]
            levels[p["level"]].add(pl)
            level_dist[p["level"]][pl - 1] += 1
            for name, _, tier in p["traits"]:
                traits[f"{name}:{tier}"].add(pl)
            for key, star, its in p["units"]:
                units[key].add(pl)
                unit_star[(key, star)].add(pl)
                for it in set(its):
                    items[it].add(pl)
                    unit_items[(key, it)].add(pl)

    out_units = {}
    for key, a in units.items():
        if a.n < min_n:
            continue
        d = a.out()
        d["stars"] = {str(s): unit_star[(key, s)].out() for s in (1, 2, 3, 4) if unit_star[(key, s)].n >= min_n}
        out_units[key] = d
    out_ui: dict[str, dict] = defaultdict(dict)
    for (key, it), a in unit_items.items():
        if a.n < min_n:
            continue
        d = a.out()
        d["delta"] = round(a.avg - units[key].avg, 3)
        out_ui[key][it] = d
    for key in out_ui:
        out_ui[key] = dict(sorted(out_ui[key].items(), key=lambda kv: -kv[1]["n"]))
    out_levels = {}
    for lv, a in sorted(levels.items()):
        d = a.out()
        d["dist"] = [round(x / a.n, 3) for x in level_dist[lv]]
        out_levels[str(lv)] = d
    times = [m["datetime"] for m in matches if m.get("datetime")]

    def day(ms):
        return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date().isoformat()

    return {
        "source": "Riot TFT match-v1（KR 排位，终局数据）",
        "matches": len(matches),
        "players": sum(len(m["players"]) for m in matches),
        "from": day(min(times)) if times else None,
        "to": day(max(times)) if times else None,
        "min_n": min_n,
        "units": dict(sorted(out_units.items(), key=lambda kv: kv[1]["avg"])),
        "items": {k: a.out() for k, a in sorted(items.items(), key=lambda kv: kv[1].avg) if a.n >= min_n},
        "unit_items": dict(out_ui),
        "levels": out_levels,
        "traits": {k: a.out() for k, a in sorted(traits.items()) if a.n >= min_n},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", type=int, default=19)
    ap.add_argument("--min", type=int, default=20)
    args = ap.parse_args()
    base = Path("data") / f"s{args.set}"
    matches = load_matches(base / "riot" / "matches.jsonl.gz")
    stats = aggregate(matches, args.min)
    path = base / "stats" / "riot.json"
    path.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{stats['matches']} 场（{stats['from']} – {stats['to']}）：棋子 {len(stats['units'])}，"
          f"装备 {len(stats['items'])}，棋子×装备 {sum(len(v) for v in stats['unit_items'].values())} → {path}")


if __name__ == "__main__":
    main()
