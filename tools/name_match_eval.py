"""评估语音 / 拼音输入下棋子名的匹配效果（结论见 docs/input-options.md）。

需要 pypinyin（pip install pypinyin，只有这个评估脚本用）。
1. 模拟语音识别的同音字错误：每个棋子名随机把 1 个字换成同音的常用字（GB2312 一级字），
   比较"按汉字精确匹配"和"按拼音匹配"能找回多少；再加上口音混淆（平翘舌、前后鼻音、n/l）。
2. 拼音首字母缩写（如 alr = 阿萝拉）是否唯一。
3. 命令词和棋子名同音的冲突。
"""
import collections
import random
import sys
from pathlib import Path

from pypinyin import Style, lazy_pinyin

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jcc.data import load_set  # noqa: E402


def py(s):
    return " ".join(lazy_pinyin(s))


def accent(p):
    for a, b in [("zh", "z"), ("ch", "c"), ("sh", "s"), ("ang", "an"), ("eng", "en"), ("ing", "in"), ("l", "n")]:
        p = p.replace(a, b)
    return p


def main(set_number=19, per_name=20, seed=0):
    sd = load_set(set_number)
    common = [c for i in range(3755) if (c := bytes([0xB0 + i // 94, 0xA1 + i % 94]).decode("gb2312", "ignore"))]
    by_py = collections.defaultdict(list)
    for c in common:
        by_py[lazy_pinyin(c)[0]].append(c)
    names = collections.defaultdict(set)
    for c in sd.champions.values():
        for n in {c.name_zh, c.display, *c.aliases}:
            n = n.replace("·", "")
            if n and all("一" <= ch <= "鿿" for ch in n):
                names[py(n)].add(c.key)
    acc = collections.defaultdict(set)
    for p, ks in names.items():
        acc[accent(p)] |= ks

    rng = random.Random(seed)
    res = collections.Counter()
    cs = [c for c in sd.champions.values() if not c.name_zh.startswith("天才")]
    for c in cs:
        n = c.name_zh.replace("·", "")
        for _ in range(per_name):
            i = rng.randrange(len(n))
            alt = [x for x in by_py[lazy_pinyin(n[i])[0]] if x != n[i]]
            if not alt:
                continue
            v = n[:i] + rng.choice(alt) + n[i + 1:]
            try:
                exact = sd.champion(v).key == c.key
            except KeyError:
                exact = False
            res["样本"] += 1
            res["汉字精确匹配找回"] += exact
            res["拼音匹配唯一找回"] += names.get(py(v), set()) == {c.key}
            res["拼音匹配有歧义"] += len(names.get(py(v), set())) > 1
            res["口音混淆后唯一找回"] += acc.get(accent(py(v)), set()) == {c.key}
    print(dict(res))

    idx = collections.defaultdict(set)
    for c in cs:
        idx["".join(lazy_pinyin(c.name_zh.replace("·", ""), style=Style.FIRST_LETTER))].add(c.name_zh)
    print("首字母缩写：", sum(len(v) for v in idx.values()), "个名字，唯一", sum(len(v) == 1 for v in idx.values()),
          "，冲突", {k: sorted(v) for k, v in idx.items() if len(v) > 1})
    for w in ["金", "下", "买", "卖", "上", "血", "级"]:
        hit = [sd.champions[k].display for k in names.get(py(w), [])]
        print(f"命令词 {w}（{py(w)}）同音棋子：{hit}")


if __name__ == "__main__":
    main()
