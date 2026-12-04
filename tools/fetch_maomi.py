"""从 maomitft.com 抓 S19 的奇遇、窃贼手套和各类奖励表。

用法：
    python tools/fetch_maomi.py --out data/s19

maomitft 把这些表放在静态文件 s19_preview_assets/s19_probability_tables.json 里（robots.txt 允许抓取）。
用到的内容：
- rewardTables：棱彩羁绊任务、真实伤害闪耀值、卡牌大师牌型、作弊码、挖掘宝藏、迅捷蟹等奖励表，
  决策引擎用来估计海克斯和羁绊的经济价值；
- thiefsGloves：窃贼手套各阶段的装备档位概率。
它的奇遇概率是 PBE 解包后按均分填的，名字也和正式服不同，所以开局事件概率仍以 datatft 为准。

站内的实时统计（api.maomitft.com）对非网页请求返回 403，不使用。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import urllib.request
from pathlib import Path

URL = "https://maomitft.com/s19_preview_assets/s19_probability_tables.json"
UA = "Mozilla/5.0 (compatible; jcc-data-fetch/0.1)"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/s19"))
    args = ap.parse_args()
    req = urllib.request.Request(URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    out = {
        "meta": {
            "source": URL,
            "upstream_sources": raw.get("sources"),
            "upstream_status": raw.get("status"),
            "upstream_fetched_at": raw.get("fetchedAt"),
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "note": "奇遇概率是 PBE 解包后均分填写，开局事件以 datatft.json 为准",
        },
        "thiefs_gloves": raw.get("thiefsGloves"),
        "reward_tables": raw.get("rewardTables"),
        "encounters_pbe": raw.get("regionEncounters"),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "maomi_tables.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {path}: {len(out['reward_tables'] or [])} 张奖励表")


if __name__ == "__main__":
    main()
