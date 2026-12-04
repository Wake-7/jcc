"""从 datatft.com 的热门阵容抓文字攻略。

用法：
    python tools/fetch_datatft_guides.py --set 19 --out data/s19/guides

datatft 网页"热门阵容"用的接口（POST，JSON）：
- /team/comps   {"season": "19"}  阵容列表
- /team/strategy {"id": "<阵容 id>"} 单套阵容的攻略：成型思路、开启条件、前/中/后期打法、装备、注意事项

棋子、装备的数字 id 用 data/s<赛季>/datatft.json 里的映射转成游戏键（先运行 tools/fetch_datatft.py）。
请求之间间隔 --delay 秒。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
import urllib.request
from pathlib import Path

API = "https://api.datatft.com"
UA = "Mozilla/5.0 (compatible; jcc-data-fetch/0.1)"


def post(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode(),
        headers={"User-Agent": UA, "Content-Type": "application/json", "Referer": "https://www.datatft.com/"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        out = json.loads(resp.read().decode("utf-8"))
    if out.get("code") != 1:
        raise RuntimeError(f"{path} 返回错误：{out.get('message')}")
    return out["data"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", type=int, default=19)
    ap.add_argument("--out", type=Path, default=Path("data/s19/guides"))
    ap.add_argument("--delay", type=float, default=1.5)
    args = ap.parse_args()

    ref = json.loads((Path("data") / f"s{args.set}" / "datatft.json").read_text(encoding="utf-8"))
    hero_by_id = {v["chess_id"]: k for k, v in ref["champions"].items()}
    equip_by_id = {k: v["key"] for k, v in ref["equip_ids"].items()}

    comps = post("/team/comps", {"season": str(args.set)})["list"]
    print(f"热门阵容 {len(comps)} 套")
    guides = []
    for i, c in enumerate(comps):
        s = post("/team/strategy", {"id": str(c["id"])})
        guides.append(
            {
                "id": s["id"],
                "title": s["title"],
                "tier": c.get("tier"),
                "difficulty": s.get("difficulty"),
                "tags": s.get("tags") or [],
                "main_unit": hero_by_id.get(str(s.get("heroId"))),
                "title_api": s.get("titleApi") or [],
                "text": {
                    "core": s.get("core") or "",
                    "open": s.get("open") or "",
                    "early": s.get("earlyDesc") or "",
                    "mid": s.get("midDesc") or "",
                    "final": s.get("finalDesc") or "",
                    "tips": s.get("tips") or [],
                },
                "equips": [
                    {
                        "unit": hero_by_id.get(str(e["heroId"])),
                        "builds": [[equip_by_id.get(str(x), str(x)) for x in build] for build in e.get("equips", [])],
                    }
                    for e in s.get("equips") or []
                ],
                "conditions": s.get("conditions"),
                "team_url": s.get("teamUrl"),
                "early_team_url": s.get("earlyTeamUrl"),
                "updated_at": s.get("updateTime"),
            }
        )
        print(f"  [{i + 1}/{len(comps)}] {c['tier']} {s['title']}")
        time.sleep(args.delay)

    args.out.mkdir(parents=True, exist_ok=True)
    out = {
        "meta": {
            "source": "https://www.datatft.com/ 热门阵容",
            "set": args.set,
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "count": len(guides),
        },
        "guides": guides,
    }
    path = args.out / "datatft.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
