"""用 Riot 官方 TFT API 抓排位对局（终局阵容、星级、装备、等级、名次）。

用法：
    python tools/fetch_riot.py --set 19 --matches 3000

接口（密钥不写在代码里：请求经过的网络代理会加上 X-Riot-Token 请求头）：
- 平台域名 kr.api.riotgames.com：/tft/league/v1/{master,grandmaster,challenger}、/tft/league/v1/entries/{段位}/{级别}
- 区域域名 asia.api.riotgames.com：/tft/match/v1/matches/by-puuid/{puuid}/ids、/tft/match/v1/matches/{id}

做法：先从天梯取玩家（赛季刚重置时高段位人很少，往下取到钻石/翡翠/铂金），
再取每个玩家最近的对局；对局里的其他玩家加入队列继续抓（段位接近）。
只保留本赛季的排位（queue 1100）。

开发者密钥限速 20 次/秒、100 次/2 分钟：默认每 1.25 秒一次请求，遇到 429 按 Retry-After 等待。

输出：
- data/s<赛季>/riot/matches.jsonl.gz：每行一场对局。不保存玩家 puuid 和昵称，
  只保留名次、等级、剩余金币、出局回合、羁绊、棋子（键、星级、装备）。
- data/s<赛季>/riot/crawl_state.json：抓取进度（含 puuid，不提交到仓库），中断后可以继续。

注意：Riot 的对局接口已不再提供海克斯，所以这里没有海克斯数据。
"""

from __future__ import annotations

import argparse
import gzip
import json
import random
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

PLATFORM = "https://kr.api.riotgames.com"
REGION = "https://asia.api.riotgames.com"
UA = "jcc-data-fetch/0.1"
RANKED_QUEUE = 1100
LADDER = [
    "/tft/league/v1/challenger",
    "/tft/league/v1/grandmaster",
    "/tft/league/v1/master",
    *(f"/tft/league/v1/entries/{tier}/{div}" for tier in ("DIAMOND", "EMERALD", "PLATINUM") for div in ("I", "II", "III", "IV")),
]


class Client:
    def __init__(self, interval: float):
        self.interval = interval
        self.last = 0.0
        self.calls = 0

    def get(self, url: str):
        for attempt in range(6):
            wait = self.last + self.interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            self.calls += 1
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    retry = float(e.headers.get("Retry-After") or 10)
                    print(f"  429，等待 {retry:.0f} 秒", flush=True)
                    time.sleep(retry + 1)
                    continue
                if e.code in (500, 502, 503, 504):
                    time.sleep(2 ** attempt)
                    continue
                if e.code in (401, 403):
                    sys.exit(f"{e.code}：密钥无效或已过期（开发者密钥 24 小时过期），请重新生成后再运行")
                if e.code == 404:
                    return None
                raise
            except (urllib.error.URLError, TimeoutError) as e:
                print(f"  网络错误 {e}，重试", flush=True)
                time.sleep(2 ** attempt)
        raise RuntimeError(f"多次失败：{url}")


def compact(match: dict) -> dict:
    """去掉玩家身份信息，只留统计要用的字段。"""
    info = match["info"]
    players = []
    for p in info["participants"]:
        players.append(
            {
                "placement": p["placement"],
                "level": p["level"],
                "gold_left": p.get("gold_left"),
                "last_round": p.get("last_round"),
                "damage": p.get("total_damage_to_players"),
                "traits": [[t["name"], t["num_units"], t["tier_current"]] for t in p.get("traits", []) if t.get("tier_current")],
                "units": [[u["character_id"], u.get("tier", 1), u.get("itemNames", [])] for u in p.get("units", [])],
            }
        )
    return {
        "id": match["metadata"]["match_id"],
        "datetime": info.get("game_datetime"),
        "length": round(info.get("game_length") or 0),
        "players": sorted(players, key=lambda p: p["placement"]),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", type=int, default=19)
    ap.add_argument("--matches", type=int, default=3000, help="本次最多新抓多少场")
    ap.add_argument("--per-player", type=int, default=20, help="每个玩家取最近多少场")
    ap.add_argument("--interval", type=float, default=1.25, help="请求间隔（秒）")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    out = args.out or Path("data") / f"s{args.set}" / "riot"
    out.mkdir(parents=True, exist_ok=True)
    state_path = out / "crawl_state.json"
    data_path = out / "matches.jsonl.gz"
    st = json.loads(state_path.read_text()) if state_path.exists() else {"seen_matches": [], "done_players": [], "queue": []}
    seen = set(st["seen_matches"])
    done = set(st["done_players"])
    queue = deque(p for p in st["queue"] if p not in done)
    cli = Client(args.interval)

    def save_state() -> None:
        st.update(seen_matches=sorted(seen), done_players=sorted(done), queue=list(queue))
        state_path.write_text(json.dumps(st))

    if not queue:
        for path in LADDER:
            data = cli.get(PLATFORM + path)
            entries = data if isinstance(data, list) else (data or {}).get("entries", [])
            entries = [e for e in entries if e.get("puuid") and not e.get("inactive")]
            print(f"天梯 {path.rsplit('/v1/', 1)[1]}：{len(entries)} 人", flush=True)
            queue.extend(e["puuid"] for e in sorted(entries, key=lambda e: -e.get("leaguePoints", 0)) if e["puuid"] not in done)
            if len(queue) >= 300:
                break

    new = kept = 0
    with gzip.open(data_path, "at", encoding="utf-8") as f:
        while queue and new < args.matches:
            puuid = queue.popleft()
            if puuid in done:
                continue
            done.add(puuid)
            ids = cli.get(f"{REGION}/tft/match/v1/matches/by-puuid/{puuid}/ids?count={args.per_player}") or []
            others = []
            for mid in ids:
                if mid in seen or new >= args.matches:
                    continue
                seen.add(mid)
                m = cli.get(f"{REGION}/tft/match/v1/matches/{mid}")
                new += 1
                if not m:
                    continue
                info = m["info"]
                if info.get("tft_set_number") != args.set or info.get("queue_id") != RANKED_QUEUE:
                    continue
                f.write(json.dumps(compact(m), ensure_ascii=False, separators=(",", ":")) + "\n")
                kept += 1
                others += [p["puuid"] for p in info["participants"] if p.get("puuid") and p["puuid"] not in done]
            random.shuffle(others)
            queue.extend(others[:3])
            if ids:
                f.flush()
                save_state()
                print(f"已抓 {new} 场（保留排位 {kept}），请求 {cli.calls} 次，队列 {len(queue)} 人", flush=True)
    save_state()
    print(f"完成：新抓 {new} 场，保留本赛季排位 {kept} 场 → {data_path}")


if __name__ == "__main__":
    main()
