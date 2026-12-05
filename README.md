# jcc：金铲铲打牌 AI

目标：给定当前局面，告诉玩家每一步怎么做（买卖、D 牌、升级、阵容、海克斯、装备）。
当前处于快速验证阶段（MVP），以 S19（Prismatic Tour，版本 19.1b）为基础。整体方案见 [docs/mvp-plan.md](docs/mvp-plan.md)。

## 已完成：第 1 步（规则 + 局面 + D 牌计算）

| 模块 | 文件 | 内容 |
|---|---|---|
| 数据抓取 | `tools/fetch_opgg.py` | 从 OP.GG 游戏指南抓 S19 的棋子、羁绊、装备、海克斯（中英文） |
| 数据抓取 | `tools/fetch_datatft.py` | 从 datatft.com 抓棋子俗称、规则表、开局事件、海克斯回合，以及棋子和装备的数字 id（攻略里用） |
| 赛季数据 | `data/s19/` | 94 个棋子、50 个羁绊、175 件装备、345 个海克斯；`rules.json` 是商店概率、卡池、经济、经验、扣血规则；`datatft.json` 是 datatft 的补充数据，测试会自动和 `rules.json` 交叉核对 |
| 数据加载 | `jcc/data.py` | 按中文名、英文名、别名、俗称（如"蜘蛛""风男"）查棋子 |
| 局面 | `jcc/state.py` | 局面 JSON 格式、持有张数、卡池剩余 |
| 经济 | `jcc/econ.py` | 利息、连胜连败、回合收入、升级花费、扣血 |
| 商店 | `jcc/shop.py` | 单格出现概率、商店抽样 |
| D 牌 | `jcc/rolldown.py` | 多目标 D 牌命中率的精确动态规划，以及用来验证的蒙特卡洛模拟 |

## 已完成：第 2 步（阵容运营卡片 + 海克斯）

| 模块 | 文件 | 内容 |
|---|---|---|
| 统计抓取 | `tools/fetch_opgg_stats.py` | 从 OP.GG 抓阵容统计和每套阵容的详情页，生成运营卡片；抓海克斯评级 |
| flight 解析 | `tools/flight.py` | 解析 OP.GG（Next.js）页面里的数据和行间引用 |
| 统计数据 | `data/s19/stats/` | `comps.json` 47 套阵容卡片，`augment_grades.json` 348 个海克斯评级，`meta.json` 统计范围 |
| 知识层 | `jcc/knowledge.py` | 加载阵容卡片；海克斯按描述自动关联羁绊、棋子、装备并分类 |

每张阵容卡片包含：平均名次、前四率、样本数；打法（几级追三星 / 几级运营）；核心棋子、目标星级、推荐装备；
需要的海克斯和纹章；成型率、平均 D 牌金币、卡点棋子；每件装备对名次的影响；散件需求；
节奏时间线（每个等级在哪个阶段、平均刷新次数、常见棋子）；备选棋子；各等级的终局阵容。

```bash
python -m jcc comps
```

```bash
python -m jcc comp "迅击鼓手 雷克顿"
```

```bash
python -m jcc augment 法师之环
```

更新统计（47 个详情页，约 3 分钟）：

```bash
python tools/fetch_opgg_stats.py --out data/s19/stats
```

注意：S19 刚上线，OP.GG 目前只提供全段位统计（不分段位），等数据积累后可以改用高段位数据。

### 运营剧本（攻略 → 结构化打法）

| 模块 | 文件 | 内容 |
|---|---|---|
| 攻略抓取 | `tools/fetch_datatft_guides.py` | 抓 datatft.com 热门阵容的文字攻略（成型思路、开启条件、前中后期打法、装备、云铲差异），棋子和装备 id 转成游戏键 |
| 攻略原文 | `data/s19/guides/datatft.json` | 35 套热门阵容攻略 |
| 运营剧本 | `data/s19/guides/playbooks.json` | 大模型从攻略抽取的结构化打法：开启条件、前期连胜/连败和过渡羁绊、选秀优先、按回合的升级/大 D/慢 D 步骤（D 到谁几星为止、卡多少利息）、解锁条件、后期补充 |
| 俗称表 | `data/s19/aliases.json` | 攻略和输入里常见的俗称、错别字（"露露""kda""羊刀""大剑"） |
| 剧本加载 | `jcc/playbook.py` | 解析名字、校验剧本（每一步的原文引用必须真实出现在攻略里），并对应到 OP.GG 阵容卡片 |

抽取格式和给大模型的提示见 [docs/playbook-extraction.md](docs/playbook-extraction.md)。

```bash
python -m jcc playbooks
```

```bash
python -m jcc playbook 雷克顿专属强化 --quotes
```

更新攻略原文（35 个请求，约 1 分钟）：

```bash
python tools/fetch_datatft_guides.py --set 19 --out data/s19/guides
```

## 已完成第一版：第 3 步（决策引擎）

| 模块 | 文件 | 内容 |
|---|---|---|
| 选阵容 | `jcc/engine/target.py` | 每套阵容估预期名次：OP.GG 成型率为基准，按你的持有张数、卡池、同阵容玩家此时的典型进度（OP.GG 时间线）调整成型概率，再按转阵容代价、散件、海克斯、被抢卡、血量、解锁条件加减 |
| 本回合操作 | `jcc/engine/turn.py` | 按运营剧本的步骤（没写回合的步骤用统计时间线定时机）决定升级、大 D / 慢 D / 存钱；D 牌命中率用精确计算；买卖牌、合装备 |
| 海克斯 | `jcc/engine/__init__.py` | 三选一时对每个选项假设"拿了它"重新评估所有阵容，选拿了之后最好的 |
| 奖励表 | `tools/fetch_maomi.py` → `data/s19/maomi_tables.json` | maomitft 的棱彩任务、真实伤害、卡牌大师、作弊码等奖励表和窃贼手套概率 |
| 对局统计 | `tools/fetch_riot.py` → `data/s19/riot/matches.jsonl.gz` | Riot 官方 API 抓 KR 排位对局（终局棋子、星级、装备、等级、名次；不存玩家身份） |
| 对局统计 | `tools/riot_stats.py` → `data/s19/stats/riot.json` | 汇总成棋子 × 星级、棋子 × 装备、终局等级、羁绊档位的名次统计；合装备时使用 |

```bash
python -m jcc advise examples/state_2-1.json
```

```bash
python -m jcc unit 阿萝拉
```

```bash
python -m jcc advise examples/state_4-1.json --quotes
```

局面文件格式见 [docs/state-format.md](docs/state-format.md)。局面文件里写 `augment_choices`（或命令行 `--augments A B C`）会给出海克斯选择；`--comp` 指定目标阵容。
每个候选阵容都列出了加减分的原因，方便核对；加 `--json` 输出 JSON，方便接到其他程序。数据来源和缺口见 [docs/step3-data.md](docs/step3-data.md)。
例子覆盖 2-1、3-2、4-1、4-2（低血量）、5-1（速 9）、6-1（冷门阵容）、6-2（10 级国风）。

## 进行中：第 4 步（验证）

| 模块 | 文件 | 内容 |
|---|---|---|
| 验证题库 | `jcc/validate.py`、`validation/cases/` | 真实局面 + 专家答案，逐项检查引擎；对照组（直接问大模型等）用同一套检查打分；扫描经验参数 |
| 跟打模式 | `jcc/play.py`、`jcc/nl.py` | 实战中每回合只输入变化（商店、买卖、胜负），局面自动延续（扣钱、三合一升星、回合收入、经验、连胜连败），随时要建议；输入可以用命令、拼音首字母，或 `--llm` 说大白话由大模型翻译；当前局面一键存成题库草稿 |
| 统计回测 | `tools/backtest.py` → `data/s19/stats/backtest.json` | 用 Riot 排位对局（独立样本）检验引擎依赖的 OP.GG 阵容统计：平均名次、成型率、成型/没成型的名次 |

```bash
python -m jcc validate
```

```bash
python -m jcc validate --prompt example_4-1
```

```bash
python -m jcc play
```

```bash
python -m jcc play --llm
```

```bash
python tools/backtest.py --set 19
```

题库格式和收集方法见 [docs/validation.md](docs/validation.md)，跟打模式的命令和实战测试流程见 [docs/play-mode.md](docs/play-mode.md)（更快的输入方式评估见 [docs/input-options.md](docs/input-options.md)），回测结果见 [docs/backtest.md](docs/backtest.md)。

## 第 5 步：阶段结论

见 [docs/mvp-conclusion.md](docs/mvp-conclusion.md)：已有的证据、还不知道的、数据缺口，以及"补 40 题专家答案后按一致率决定是否投入完整方案"的建议和判断标准。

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

每天更新统计（OP.GG 阵容统计是 72 小时滚动窗口，赛季初变化快）：

```bash
bash tools/refresh.sh
```

更新赛季数据：

```bash
python tools/fetch_opgg.py --set 19 --out data/s19
```

```bash
python tools/fetch_datatft.py --set 19 --out data/s19
```

Riot 对局统计（需要 Riot 开发者密钥，由网络代理加到请求头里，24 小时过期）：

```bash
python tools/fetch_riot.py --set 19 --matches 3000
```

```bash
python tools/riot_stats.py --set 19
```

运行测试：

```bash
python -m pytest -q
```

## D 牌计算的假设

- 一次刷新的 5 个格子相互独立，按刷新前的卡池计算；买走的卡会从卡池扣掉，影响后续刷新。
- 卡池只能扣掉看得见的棋子（自己和局面里填写的对手棋子）。
- 未解锁的棋子不进本人商店，解锁后进入共享卡池（已确认）。7 费棋子全部需要解锁，解锁后暂按 5 费档的概率计算，卡池每个 9 张，购买价格仍是 7 金币。
- 停手线只限制刷新，不限制购买。

## 特殊规则

- **11 级**：国风(4) 时可在 2 份绘卷里选 1 份，选【异兽绘卷】后 10 级可继续升到 11 级（需要 999 经验，每赢一场玩家对战 +250），连续输掉 2 场会出局。局面里有棋子携带"异兽绘卷"时自动启用。
- **开局事件**：局面 JSON 里填 `"opening_event": "更便宜的等级"`，每级所需经验减 2。其他开局事件见 `data/s19/datatft.json` 的 `opening_events`。
- **8 阶段**基础扣血 150。

## 待确认的规则

见 `data/s19/rules.json` 里的 `open_questions`：7 费按 5 费档计算是暂定规则、10 级升 11 级能否用金币买经验、买经验的价格、金铲铲与英雄联盟版云顶的规则差异。
