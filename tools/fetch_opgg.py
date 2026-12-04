"""从 OP.GG 游戏指南页抓取某个赛季的棋子、羁绊、装备、海克斯数据，规整成 data/s<赛季>/ 下的 JSON。

用法：
    python tools/fetch_opgg.py --set 19 --out data/s19

数据来源：https://op.gg/tft/game-guide/champions （英文）和 https://op.gg/zh-cn/tft/game-guide/champions （中文）。
页面是 Next.js 渲染的，数据在 self.__next_f.push(...) 的 flight 载荷里，本脚本把它拼起来再解析。
商店概率、卡池、经济等规则表在 data/s<赛季>/rules.json，手工维护（见该文件里的 sources）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import urllib.request
from pathlib import Path

URLS = {
    "en": "https://op.gg/tft/game-guide/champions",
    "zh": "https://op.gg/zh-cn/tft/game-guide/champions",
}
UA = "Mozilla/5.0 (compatible; jcc-data-fetch/0.1)"


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def flight_payload(html: str) -> str:
    parts = re.findall(r'self\.__next_f\.push\(\[1,(".*?")\]\)</script>', html, flags=re.S)
    return "".join(json.loads(p) for p in parts)


def extract_catalog(html: str) -> dict:
    payload = flight_payload(html)
    m = re.search(r'\{"tab":"champions","i18n":"[^"]*","data":', payload)
    if not m:
        raise RuntimeError("页面结构变了：找不到 champions 数据块")
    data, _ = json.JSONDecoder().raw_decode(payload, m.end())
    return data


def normalize(en: dict, zh: dict, set_number: int) -> dict[str, list | dict]:
    if en["season"] != set_number:
        raise RuntimeError(f"页面赛季是 {en['season']}，不是 {set_number}")
    zh_names = {
        kind: {x["key"]: x["name"] for x in zh[kind]}
        for kind in ("champions", "traits", "items", "augments")
    }
    zh_desc = {
        kind: {x["key"]: x.get("description") for x in zh[kind]}
        for kind in ("traits", "items", "augments")
    }

    champions = []
    for c in en["champions"]:
        champions.append(
            {
                "key": c["key"],
                "name_en": c["name"],
                "name_zh": zh_names["champions"].get(c["key"]),
                "aliases": [],
                "cost": c["cost"],
                "traits": [t["key"] for t in c["traits"]],
                "unlockable": bool(c["unlock"]),
                "unlock_condition": c["unlock"],
                "stats": c.get("stats"),
                "ability_en": (c.get("ability") or {}).get("description"),
            }
        )

    # 重名棋子（如 K/DA 阿卡丽和真实伤害阿卡丽）加上"名字（第一个羁绊）"形式的别名，方便按名字输入
    trait_zh = {t["key"]: zh_names["traits"].get(t["key"]) or t["name"] for t in en["traits"]}
    trait_en = {t["key"]: t["name"] for t in en["traits"]}
    for lang, names in (("zh", trait_zh), ("en", trait_en)):
        field = f"name_{lang}"
        counts: dict[str, int] = {}
        for c in champions:
            counts[c[field]] = counts.get(c[field], 0) + 1
        for c in champions:
            if counts[c[field]] > 1 and c["traits"]:
                c["aliases"].append(f"{c[field]}({names[c['traits'][0]]})")

    traits = []
    for t in en["traits"]:
        traits.append(
            {
                "key": t["key"],
                "name_en": t["name"],
                "name_zh": zh_names["traits"].get(t["key"]),
                "category": t["category"],
                "unique": t["isUnique"],
                "breakpoints": [lv["count"] for lv in t["levels"]],
                "champions": [c["key"] for c in t["champions"]],
                "description_en": t.get("description"),
                "description_zh": zh_desc["traits"].get(t["key"]),
            }
        )

    items = []
    for i in en["items"]:
        items.append(
            {
                "key": i["key"],
                "name_en": i["name"],
                "name_zh": zh_names["items"].get(i["key"]),
                "category": i["category"],
                "recipe": i.get("compositions") or [],
                "trait": i.get("affectedTraitKey"),
                "description_en": i.get("description"),
                "description_zh": zh_desc["items"].get(i["key"]),
            }
        )

    augments = []
    for a in en["augments"]:
        augments.append(
            {
                "key": a["key"],
                "name_en": a["name"],
                "name_zh": zh_names["augments"].get(a["key"]),
                "tier": a.get("tier"),
                "description_en": a.get("description"),
                "description_zh": zh_desc["augments"].get(a["key"]),
            }
        )

    meta = {
        "set": set_number,
        "version": en["version"],
        "source": URLS,
        "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "counts": {
            "champions": len(champions),
            "traits": len(traits),
            "items": len(items),
            "augments": len(augments),
        },
    }
    return {
        "meta": meta,
        "champions": champions,
        "traits": traits,
        "items": items,
        "augments": augments,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", type=int, default=19)
    ap.add_argument("--out", type=Path, default=Path("data/s19"))
    args = ap.parse_args()

    en = extract_catalog(fetch(URLS["en"]))
    zh = extract_catalog(fetch(URLS["zh"]))
    out = normalize(en, zh, args.set)

    args.out.mkdir(parents=True, exist_ok=True)
    for name, content in out.items():
        path = args.out / f"{name}.json"
        path.write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {path}")
    print(json.dumps(out["meta"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
