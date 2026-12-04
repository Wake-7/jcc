"""从 OP.GG 抓 S19 的阵容统计和海克斯评级，生成运营卡片。

用法：
    python tools/fetch_opgg_stats.py --out data/s19/stats

输出：
- comps.json：每套阵容一张运营卡片（核心棋子、目标星级、装备优先级、D 牌等级、节奏时间线、成型成本等），
  全部来自 OP.GG 统计的真实对局；
- augment_grades.json：海克斯评级（OP/S/A/B/C，OP.GG 参考高分玩家和内容作者给出）；
- meta.json：统计范围（对局数、版本、更新时间、段位范围）。

每个阵容详情页抓一次，请求之间间隔 --delay 秒。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

import flight

BASE = "https://op.gg/zh-cn/tft"
UA = "Mozilla/5.0 (compatible; jcc-data-fetch/0.1)"


def get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def load_page(url: str) -> flight.Resolver:
    return flight.Resolver(flight.rows(flight.payload(get(url))))


def key(x) -> str | None:
    return x.get("key") if isinstance(x, dict) else None


# ---------- 阵容列表 ----------
def fetch_comp_list() -> tuple[list[dict], dict]:
    r = load_page(f"{BASE}/meta-trends/comps")
    holder = flight.find_in_rows(r.rows, lambda d: "tables" in d and "value" in d and "comps" in d.get("value", {}))
    if holder is None:
        raise RuntimeError("页面结构变了：找不到阵容列表")
    holder = r.resolve(holder)
    tables, value = holder["tables"], holder["value"]
    champs, items, traits = tables["champions"], tables["items"], tables["traits"]

    comps = []
    for c in value["comps"]:
        comps.append(
            {
                "id": c["id"],
                "name": c["name"],
                "tier": c["stats"]["tier"],
                "stats": {
                    "avg_placement": c["stats"]["avgPlacement"],
                    "top4_rate": c["stats"]["top4Rate"],
                    "win_rate": c["stats"]["winRate"],
                    "pick_rate_per_lobby": c["stats"]["pickRatePerLobby"],
                    "games": c["stats"]["count"],
                    "small_sample": c["stats"]["smallSample"],
                },
                "final_level": c["level"],
                "roll_level": c["strategyLevel"],
                "is_reroll": c["isReroll"],
                "difficulty": c["difficulty"],
                "requirements": [
                    {"type": b["type"], "key": b["key"], "name": b["name"]} for b in c.get("requirementBadges", [])
                ],
                "units": [
                    {
                        "key": champs[u["champion"]]["key"],
                        "star": u["star"],
                        "core": u["isCore"],
                        "priority": u["priority"],
                        "role": u["role"],
                        "items": [items[i]["key"] for i in u["items"]],
                    }
                    for u in c["units"]
                ],
                "flex_units": [champs[u["champion"]]["key"] if isinstance(u, dict) else champs[u]["key"]
                               for u in c.get("flexUnits", [])],
                "traits": [{"key": traits[t["trait"]]["key"], "count": t["count"]} for t in c["traits"]],
            }
        )
    meta = dict(value["metadata"])
    meta["filters"] = value["filters"]
    return comps, meta


# ---------- 阵容详情 ----------
def fetch_comp_detail(comp_id: str) -> dict:
    q = urllib.parse.urlencode({"deckId": comp_id, "region": "global", "tier": "ALL", "window": 72})
    r = load_page(f"{BASE}/meta-trends/comps?{q}")
    holder = flight.find_in_rows(r.rows, lambda d: "guide" in d and "comp" in d)
    if holder is None:
        raise RuntimeError(f"找不到阵容 {comp_id} 的详情")
    return r.resolve(holder)["guide"]


def normalize_guide(g: dict) -> dict:
    out: dict = {}

    cb = g.get("cardBoard") or {}
    if cb.get("available"):
        out["card_board"] = {
            "roll_level": cb.get("level"),
            "level_kind": cb.get("levelKind"),
            "slots": [
                {
                    "key": key(s["unit"]),
                    "target_star": s.get("targetStar"),
                    "three_star_reach_rate": s.get("threeStarReachRate"),
                    "flex": s.get("flex"),
                    "items": [key(i) for i in (s["unit"].get("items") or []) if key(i)],
                    "role": s["unit"].get("role"),
                }
                for s in cb.get("slots", [])
            ],
        }

    cond = g.get("conditions") or {}
    emblem = cond.get("emblem") or {}
    out["conditions"] = {
        "reroll_type": cond.get("rerollType"),
        "emblem": key(emblem.get("item")),
        "emblem_rate": emblem.get("observedRate"),
        "emblem_required": cond.get("emblemRequired"),
        "hero_augment": key(cond.get("heroAugment")) if isinstance(cond.get("heroAugment"), dict) else cond.get("heroAugment"),
        "build": (cond.get("sourceHeroAugment") or {}).get("build"),
    }

    comp = g.get("completion") or {}
    if comp:
        out["completion"] = {
            "level": comp.get("level"),
            "reach_rate": comp.get("reachRate"),
            "roll_gold": comp.get("rollGold"),
            "level_gold": comp.get("levelGold"),
            "effective_gold": comp.get("effectiveGold"),
            "target_star": comp.get("targetStar"),
            "bottleneck_unit": key(comp.get("bottleneckUnit")),
        }

    perf = g.get("performance") or {}
    if perf.get("available"):
        axis = perf.get("completionAxis") or {}
        dep = perf.get("dependencies") or {}
        held = (perf.get("held") or {}).get("distribution") or {}
        out["performance"] = {
            "modal_finish_level": dep.get("modalFinishLevel"),
            "item_placement_delta": dep.get("itemPlacementDelta"),
            "star_placement_delta": dep.get("starPlacementDelta"),
            "contest_placement_delta": dep.get("contestPlacementDelta"),
            "completion_criterion": axis.get("criterion"),
            "completion_rate": axis.get("reachRate"),
            "reached_avg_placement": (axis.get("reached") or {}).get("avgPlacement"),
            "stalled_avg_placement": (axis.get("stalled") or {}).get("avgPlacement"),
            "stabilization_rounds": (perf.get("timeline") or {}).get("stabilizationRounds"),
            "placement_std": held.get("placementStdDev"),
            "bottom_rate": held.get("bottomRate"),
        }

    deps = g.get("dependencies") or {}
    out["dependencies"] = {
        "items": [{"key": key(d["unit"]), "role": d["role"], "dependency": d["dependency"]} for d in deps.get("items", [])],
        "stars": [
            {"key": key(d["unit"]), "role": d["role"], "dependency": d["dependency"], "target_star": d.get("targetStar")}
            for d in deps.get("stars", [])
        ],
    }

    def items(lst):
        return [
            {"key": key(x["item"]), "delta": x.get("delta"), "hold_rate": x.get("holdRate"), "category": x.get("itemCategory")}
            for x in lst or []
            if key(x.get("item"))
        ]

    out["item_priority"] = [
        {
            "unit": key(p["unit"]),
            "priority": p.get("priority"),
            "core": items(p.get("core")),
            "important": items(p.get("important")),
            "optional": items(p.get("optional")),
            "artifact": items(p.get("artifact")),
        }
        for p in g.get("itemPriority") or []
    ]
    out["core_components"] = [{"key": key(c["item"]), "copies": c["copies"]} for c in g.get("coreComponents") or []]

    tl = g.get("timeline") or {}
    if tl.get("available"):
        out["timeline"] = [
            {
                "level": lv.get("level"),
                "stage": lv.get("stage"),
                "average_rolls": lv.get("averageRolls"),
                "round_win_rate": lv.get("roundWinRate"),
                "units": [
                    {"key": key(u["unit"]), "star": u["unit"].get("star"), "rate": u.get("appearanceRate")}
                    for u in lv.get("units", [])
                ],
            }
            for lv in tl.get("levels", [])
        ]

    out["situational_units"] = [key(s["unit"]) for s in g.get("situationalUnits") or [] if key(s.get("unit"))]
    out["finish_boards"] = [
        {
            "level": fb.get("level"),
            "end_rate": fb.get("endRate"),
            "boards": [[{"key": key(u), "star": u.get("star")} for u in b.get("units", [])] for b in fb.get("boards", [])[:3]],
        }
        for fb in g.get("finishBoards") or []
    ]
    return out


# ---------- 海克斯评级 ----------
def fetch_augment_grades() -> list[dict]:
    r = load_page(f"{BASE}/meta-trends/augments")
    holder = flight.find_in_rows(
        r.rows, lambda d: isinstance(d.get("augments"), list) and d["augments"] and isinstance(d["augments"][0], dict)
        and "opTier" in d["augments"][0]
    )
    if holder is None:
        raise RuntimeError("找不到海克斯评级")
    return [{"key": a["key"], "grade": a["opTier"], "source_version": a.get("sourceVersion")} for a in holder["augments"]]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/s19/stats"))
    ap.add_argument("--delay", type=float, default=1.5)
    ap.add_argument("--limit", type=int, default=0, help="只抓前 N 套阵容的详情（调试用）")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    comps, meta = fetch_comp_list()
    print(f"阵容 {len(comps)} 套，对局数 {meta.get('gameCount')}，版本 {meta.get('currentPatch')}")
    for i, c in enumerate(comps):
        if args.limit and i >= args.limit:
            break
        try:
            c["guide"] = normalize_guide(fetch_comp_detail(c["id"]))
            print(f"  [{i + 1}/{len(comps)}] {c['name']}")
        except Exception as e:  # 单个阵容失败不影响其他
            c["guide"] = None
            print(f"  [{i + 1}/{len(comps)}] {c['name']} 详情失败：{e}")
        time.sleep(args.delay)

    grades = fetch_augment_grades()
    print(f"海克斯评级 {len(grades)} 个")

    meta_out = {
        "source": f"{BASE}/meta-trends/comps",
        "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "patch": meta.get("currentPatch"),
        "game_count": meta.get("gameCount"),
        "updated_at": meta.get("updatedAt"),
        "filters": meta.get("filters"),
        "population": meta.get("population"),
    }
    for name, content in (("comps", comps), ("augment_grades", grades), ("meta", meta_out)):
        (args.out / f"{name}.json").write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
