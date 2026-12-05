#!/usr/bin/env bash
# 每天更新统计：OP.GG 阵容统计和海克斯评级（72 小时滚动窗口，赛季初变化快）→ Riot 统计 → 回测报告。
# 用法（在仓库根目录）：bash tools/refresh.sh [--riot N]
#   --riot N：先用 Riot API 新抓 N 场对局（需要有效的开发者密钥，由网络代理加到请求头里）
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "${1:-}" = "--riot" ]; then
  python tools/fetch_riot.py --set 19 --matches "${2:?需要场数}"
fi
(cd tools && python fetch_opgg_stats.py --out ../data/s19/stats)
python tools/riot_stats.py --set 19
python tools/backtest.py --set 19 --doc docs/backtest.md
python -m pytest -q
