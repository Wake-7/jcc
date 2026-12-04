# jcc：金铲铲打牌 AI

目标：给定当前局面，告诉玩家每一步怎么做（买卖、D 牌、升级、阵容、海克斯、装备）。
当前处于快速验证阶段（MVP），以 S19（Prismatic Tour，版本 19.1b）为基础。整体方案见 [docs/mvp-plan.md](docs/mvp-plan.md)。

## 已完成：第 1 步（规则 + 局面 + D 牌计算）

| 模块 | 文件 | 内容 |
|---|---|---|
| 数据抓取 | `tools/fetch_opgg.py` | 从 OP.GG 游戏指南抓 S19 的棋子、羁绊、装备、海克斯（中英文） |
| 数据抓取 | `tools/fetch_datatft.py` | 从 datatft.com 抓棋子俗称、规则表、开局事件、海克斯回合 |
| 赛季数据 | `data/s19/` | 94 个棋子、50 个羁绊、175 件装备、345 个海克斯；`rules.json` 是商店概率、卡池、经济、经验、扣血规则；`datatft.json` 是 datatft 的补充数据，测试会自动和 `rules.json` 交叉核对 |
| 数据加载 | `jcc/data.py` | 按中文名、英文名、别名、俗称（如"蜘蛛""风男"）查棋子 |
| 局面 | `jcc/state.py` | 局面 JSON 格式、持有张数、卡池剩余 |
| 经济 | `jcc/econ.py` | 利息、连胜连败、回合收入、升级花费、扣血 |
| 商店 | `jcc/shop.py` | 单格出现概率、商店抽样 |
| D 牌 | `jcc/rolldown.py` | 多目标 D 牌命中率的精确动态规划，以及用来验证的蒙特卡洛模拟 |

## 用法

```bash
python -m jcc odds --level 7
```

```bash
python -m jcc info examples/state_3-2.json
```

```bash
python -m jcc roll examples/state_3-2.json --target 安妮:3 --target 伊泽瑞尔:3 --stop 10
```

```bash
python -m jcc roll examples/state_3-2.json --target 安妮:3 --sweep
```

目标写法：`名字:星级`（3 星 = 9 张）或 `名字=张数`。重名棋子用别名，例如 `阿卡丽(K/DA)`。
加 `--mc 20000` 会附带蒙特卡洛模拟结果做对照。

更新赛季数据：

```bash
python tools/fetch_opgg.py --set 19 --out data/s19
```

```bash
python tools/fetch_datatft.py --set 19 --out data/s19
```

运行测试：

```bash
python -m pytest -q
```

## D 牌计算的假设

- 一次刷新的 5 个格子相互独立，按刷新前的卡池计算；买走的卡会从卡池扣掉，影响后续刷新。
- 卡池只能扣掉看得见的棋子（自己和局面里填写的对手棋子）。
- 未解锁的棋子不进本人商店。7 费棋子全部需要解锁，解锁后暂按 5 费档的概率计算，卡池每个 9 张，购买价格仍是 7 金币。
- 停手线只限制刷新，不限制购买。

## 特殊规则

- **11 级**：国风(4) 时可在 2 份绘卷里选 1 份，选【异兽绘卷】后 10 级可继续升到 11 级（需要 999 经验，每赢一场玩家对战 +250），连续输掉 2 场会出局。局面里有棋子携带"异兽绘卷"时自动启用。
- **开局事件**：局面 JSON 里填 `"opening_event": "更便宜的等级"`，每级所需经验减 2。其他开局事件见 `data/s19/datatft.json` 的 `opening_events`。
- **8 阶段**基础扣血 150。

## 待确认的规则

见 `data/s19/rules.json` 里的 `open_questions`：7 费按 5 费档计算是暂定规则、解锁棋子的卡池规则、10 级升 11 级能否用金币买经验、买经验的价格、金铲铲与英雄联盟版云顶的规则差异。
