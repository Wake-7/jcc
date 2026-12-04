"""从 datatft.com 抓某个赛季的游戏资料，规整成 data/s<赛季>/datatft.json。

用法：
    python tools/fetch_datatft.py --set 19 --out data/s19

datatft 是 Vite 单页应用，游戏资料是一个带哈希的静态 JSON（h5-data-cn-<赛季>-<hash>.json），
地址写在 loadData-<hash>.js 里。本脚本按 首页 → 入口 JS → loadData JS → 资料 JSON 的顺序找到它。

用到的内容：
- 棋子俗称和搜索名（作为输入别名，比如"蜘蛛""风男"）；
- 规则表（商店概率、卡池、经验、连胜连败、扣血），用来和 rules.json 交叉核对；
- 开局事件（每局随机，会改经验、经济等规则）和海克斯回合。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import urllib.request
from pathlib import Path

BASE = "https://www.datatft.com"
UA = "Mozilla/5.0 (compatible; jcc-data-fetch/0.1)"


def get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def find_data_url(set_number: int) -> str:
    home = get(f"{BASE}/?lang=zh")
    entry = re.search(r'data-datatft-entry="modern"[^>]*src="(/assets/index-[^"]+\.js)"', home)
    if not entry:
        raise RuntimeError("找不到入口 JS")
    index_js = get(BASE + entry.group(1))
    loader = re.search(r"(loadData-[A-Za-z0-9_-]+\.js)", index_js)
    if not loader:
        raise RuntimeError("找不到 loadData JS")
    loader_js = get(f"{BASE}/assets/{loader.group(1)}")
    m = re.search(rf'"(h5-data-cn-{set_number}-[A-Za-z0-9_-]+\.json)"', loader_js)
    if not m:
        raise RuntimeError(f"datatft 上没有 S{set_number} 的资料")
    return f"{BASE}/assets/{m.group(1)}"


def pct(s: str) -> int:
    return 0 if s in ("-", "") else int(s.rstrip("%"))


def normalize(raw: dict, set_number: int, url: str) -> dict:
    s = str(set_number)
    heroes = raw[f"heros{s}"]

    aliases = {}
    for h in heroes:
        names = set(h.get("searchNames", {}).get("CN", []))
        names |= {h.get("nickname") or "", h.get("title") or ""}
        names |= set(h.get("otherNames") or [])
        names.discard("")
        names.discard(h["displayName"])
        aliases[h["key"]] = {"name_zh": h["displayName"], "cost": h["price"], "aliases": sorted(names),
                             "unlock_condition_zh": h.get("unlockDesc"), "chess_id": str(h.get("chessId"))}

    equips = {}
    for e in raw.get(f"equips{s}", []):
        equips[str(e["equipId"])] = {"key": e.get("key"), "name_zh": e.get("name"), "name_jcc": e.get("jccname")}

    rates = [pct(x) for x in raw[f"rates{s}"]]
    rows = [rates[i : i + 5] for i in range(0, len(rates), 5)]
    # 第一行是 1–2 级（两级相同），之后依次是 3 级、4 级……
    shop_odds = {"1": rows[0], "2": rows[0]}
    for i, row in enumerate(rows[1:], start=3):
        shop_odds[str(i)] = row

    streak = {}
    for i, g in enumerate(raw[f"golds{s}"], start=1):
        if g != "-":
            streak[str(i)] = int(re.match(r"\d+", g).group())

    exps = raw[f"exps{s}"]  # 依次是 2→3、3→4…… 所需经验
    xp_to_next = {"1": 0}
    for i, x in enumerate(exps, start=2):
        xp_to_next[str(i)] = x

    regions = []
    for group in raw.get(f"regions{s}", []):
        for name, desc in group.get("list", []):
            m = re.match(r"(.+?)（([\d.]+)%）", name)
            regions.append({"name": m.group(1) if m else name, "chance_pct": float(m.group(2)) if m else None,
                            "description": desc})

    augments = []
    for tier, group in zip(("silver", "gold", "prismatic"), raw.get(f"hexs{s}", [])):
        for a in group:
            augments.append({"key": a.get("hexId"), "name_zh": a.get("name"), "tier": tier,
                             "rounds": a.get("round"), "description_zh": a.get("desc")})

    return {
        "meta": {
            "set": set_number,
            "source": url,
            "database_update_time": raw.get("databaseUpdateTime"),
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        },
        "champions": aliases,
        "equip_ids": equips,
        "rules": {
            "shop_odds": shop_odds,
            "pool_size_per_champion": dict(zip(["1", "2", "3", "4", "5"], raw[f"quantitys{s}"])),
            "xp_to_next_level": xp_to_next,
            "streak_bonus": streak,
            "stage_damage": {str(i): v for i, v in enumerate(raw[f"hps{s}"], start=1)},
            "per_surviving_unit": raw[f"damages{s}"],
        },
        "opening_events": regions,
        "augments": augments,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", type=int, default=19)
    ap.add_argument("--out", type=Path, default=Path("data/s19"))
    args = ap.parse_args()

    url = find_data_url(args.set)
    raw = json.loads(get(url))
    out = normalize(raw, args.set, url)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "datatft.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {path}: {len(out['champions'])} 个棋子，{len(out['opening_events'])} 个开局事件，"
          f"{len(out['augments'])} 个海克斯")


if __name__ == "__main__":
    main()
