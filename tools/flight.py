"""解析 Next.js（App Router）页面里的 flight 数据。

页面把数据放在 self.__next_f.push([1,"..."]) 里，拼起来是若干行 `<十六进制 id>:<JSON>`。
行与行之间用 "$<id>:<路径>" 字符串互相引用（例如 "$7f:props:children:props:data:comp:units:0:traits"），
resolve() 会把这些引用展开成真实对象。
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

REF = re.compile(r"^\$([0-9a-f]+):(.+)$")


def payload(html: str) -> str:
    parts = re.findall(r'self\.__next_f\.push\(\[1,(".*?")\]\)</script>', html, flags=re.S)
    return "".join(json.loads(p) for p in parts)


def rows(text: str) -> dict[str, Any]:
    """把 flight 文本拆成 {行 id: JSON 对象}，非 JSON 的行跳过。"""
    out: dict[str, Any] = {}
    for m in re.finditer(r"(?m)^([0-9a-f]+):", text):
        start = m.end()
        if start < len(text) and text[start] in "[{\"":
            try:
                obj, _ = json.JSONDecoder().raw_decode(text, start)
            except json.JSONDecodeError:
                continue
            out.setdefault(m.group(1), obj)
    return out


class Resolver:
    def __init__(self, rows: dict[str, Any]):
        self.rows = rows

    def _walk(self, row: str, path: str) -> Any:
        obj = self.rows[row]
        for seg in path.split(":"):
            if isinstance(obj, list):
                # React 元素编码为 ["$", 类型, key, props]，路径里的 "props" 指第 4 项
                if seg == "props" and len(obj) >= 4 and obj[0] == "$":
                    obj = obj[3]
                else:
                    obj = obj[int(seg)]
            else:
                obj = obj[seg]
        return obj

    def resolve(self, obj: Any, depth: int = 0) -> Any:
        if depth > 50:
            return obj
        if isinstance(obj, str):
            m = REF.match(obj)
            if m and m.group(1) in self.rows:
                try:
                    return self.resolve(self._walk(m.group(1), m.group(2)), depth + 1)
                except (KeyError, IndexError, ValueError, TypeError):
                    return obj
            return obj
        if isinstance(obj, list):
            return [self.resolve(x, depth + 1) for x in obj]
        if isinstance(obj, dict):
            return {k: self.resolve(v, depth + 1) for k, v in obj.items()}
        return obj


def find(obj: Any, pred: Callable[[dict], bool]) -> dict | None:
    """在嵌套结构里找第一个满足条件的字典。"""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if pred(cur):
                return cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


def find_in_rows(rws: dict[str, Any], pred: Callable[[dict], bool]) -> dict | None:
    for obj in rws.values():
        hit = find(obj, pred)
        if hit is not None:
            return hit
    return None
