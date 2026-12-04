# 验证题库：用专家答案检查和校准引擎

引擎里有一些凭经验定的参数（转阵容代价 `SWITCH_COST`、海克斯评级权重 `GRADE_WEIGHT`、血量危险线 `HP_DANGER` 等）。
公开数据只有终局结果，没法直接判断"这一回合该不该 D"。所以需要一套**真实局面 + 专家答案**的题库：
引擎给出建议，和专家答案逐项对比，再扫描参数，挑和专家一致最多的取值。

## 一道题怎么写

一题一个 JSON 文件，放在 `validation/cases/`。局面格式和 `examples/state_*.json` 一样（棋子、装备、海克斯都可以写中文名或俗称）。

```json
{
  "id": "3-2-护卫-拉6D",
  "source": "张三，2026-12-05 高分段对局录像 12:30",
  "state": {
    "stage": "3-2", "level": 5, "xp": 2, "gold": 48, "hp": 74, "streak": -2,
    "board": [{"unit": "烈娜塔", "star": 1}, {"unit": "内瑟斯", "star": 2}],
    "bench": [{"unit": "烈娜塔", "star": 1}],
    "shop": ["烈娜塔", "布隆", "安妮", "伊泽瑞尔", "盖伦"],
    "augments": ["法师之环"],
    "item_components": ["锁子甲", "负极斗篷"]
  },
  "augment_choices": ["救生员值班中", "C位的觉悟", "志存高远"],
  "expect": {
    "comp": ["护卫"],
    "carry": "烈娜塔",
    "level": true,
    "roll": "all_in",
    "buy": ["烈娜塔"],
    "not_sell": ["内瑟斯"]
  },
  "weight": 1
}
```

`expect` 只写专家**确定**的项，不确定的不写：

| 项 | 含义 |
|---|---|
| `comp` | 目标阵容名里包含其中任意一个词（阵容名见 `python -m jcc comps`） |
| `carry` | 主 C |
| `augment` | 三选一选哪个（需要 `augment_choices`） |
| `level` | 这回合升不升级（`true` / `false`） |
| `roll` | `no` 不 D；`yes` D；`all_in` D 到 10 金币以下；`slow` D 但保留 20 金币以上 |
| `buy` / `not_buy` | 要买 / 不能买的棋子 |
| `sell` / `not_sell` | 要卖 / 不能卖的棋子 |
| `item` | 要合的装备 |

`weight` 可以给关键局面加权（默认 1）。也可以用 `"state_file": "examples/state_4-1.json"` 引用已有局面文件。

## 运行

```bash
python -m jcc validate
```

`-v` 会把通过的检查项也列出来。题目写错（名字不认识等）会单独报出来，不影响其他题。

扫描参数（列出每组取值的加权得分，从高到低）：

```bash
python -m jcc validate --sweep target.SWITCH_COST=0.4,0.8,1.2 --sweep GRADE_WEIGHT=0.05,0.1,0.2
```

参数名可以写 `模块.名字`（模块在 `jcc/engine/` 下）或只写名字；只支持数值参数。

## 对照组：直接问大模型

MVP 要回答"本 AI 是否明显好于直接问大模型"。每道题生成一段中文提问：

```bash
python -m jcc validate --prompt example_4-1
```

把提问发给要对比的模型（或请普通玩家作答），回答按提问里给的 JSON 格式记在题目的 `baselines` 里，名字自定：

```json
"baselines": {
  "llm": {"comp": "法师 阿萝拉", "carry": "阿萝拉", "augment": null, "level": true,
          "roll": "no", "keep_gold": null, "buy": ["阿萝拉"], "sell": ["卡特琳娜"], "item": []}
}
```

`python -m jcc validate` 会用和引擎完全相同的检查给每个对照组打分；某道题没有该对照组的回答时记 0 分。
提问里不含引擎的输出，也不提示答案，对照组之间公平。

## 题目草稿

`validation/drafts/` 里有 40 道自动生成的草稿（`python tools/make_case_drafts.py`）：按 OP.GG 各阵容在 2-1 / 3-2 / 4-1 / 4-2 / 5-1 等回合
的常见棋子和星级抽样场上阵容，金币、血量、连胜连败、商店、散件、海克斯按阶段随机，2-1 / 3-2 / 4-2 带海克斯三选一。
专家拿到草稿后：

1. 把不合实战的地方改掉（棋子、金币、血量都可以改），草稿只是省去从零录局面；
2. **不要先看引擎的建议**，独立填写 `expect`；
3. 把文件移到 `validation/cases/`。

## 建议的收集方式

- 20–40 题起步，覆盖 2-1 / 3-2 / 4-1 / 4-2 / 5-1 这些关键回合，以及"血量危险要不要 D""要不要转阵容""海克斯三选一"几类典型问题。
- 每题最好由两位以上高分段玩家独立作答，答案不一致的项不写进 `expect`（说明这一步本来就有争议）。
- 题目和参数一起改：先加题，看哪类题不符，再调对应参数或规则，避免只为几道题过拟合。

现在 `validation/cases/` 里只有四道示例题（和单元测试的期望一致），还没有专家答案。
