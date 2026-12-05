"""自然语言层：用假的大模型客户端检查"翻译 → 执行 → 汇报"的流程（不调用真实接口）。"""
from types import SimpleNamespace as NS

import pytest

from jcc.play import Session


class FakeClient:
    """按顺序返回预设的回复，并记录收到的请求。"""

    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        self.requests.append({**kw, "messages": list(kw["messages"])})
        return self.replies.pop(0)


def tool_call(cmds, id="t1"):
    return NS(stop_reason="tool_use", content=[NS(type="tool_use", id=id, name="run_commands", input={"commands": cmds})])


def text(t):
    return NS(stop_reason="end_turn", content=[NS(type="text", text=t)])


def test_translator_runs_commands_and_reports():
    pytest.importorskip("anthropic")
    from jcc.nl import Translator

    s = Session()
    for c in ["回合 2-1", "级 4", "金 20", "场 阿萝拉", "备 阿萝拉"]:
        s.execute(c)
    fake = FakeClient([tool_call(["店 阿萝拉 安妮 - - -", "买 阿萝拉", "建议"]), text("阿萝拉 2 星了，继续存钱。")])
    out = Translator(s, client=fake).handle("商店有阿萝拉和安妮，我买了阿萝拉，接下来怎么办")
    assert "升到 2 星" in out and "【本回合】" in out and out.endswith("阿萝拉 2 星了，继续存钱。")
    assert s.state.gold == 20 - s.sd.champion("阿萝拉").cost
    # 第二次请求带上了命令执行结果；局面放在用户消息里，系统提示不变（可缓存）
    second = fake.requests[1]["messages"]
    assert second[-1]["content"][0]["type"] == "tool_result" and "升到 2 星" in second[-1]["content"][0]["content"]
    assert "当前局面" in fake.requests[0]["messages"][0]["content"]
    assert fake.requests[0]["system"] == fake.requests[1]["system"]


def test_translator_sees_errors_and_can_fix():
    pytest.importorskip("anthropic")
    from jcc.nl import Translator

    s = Session()
    s.execute("金 10")
    fake = FakeClient([tool_call(["买 阿萝拉阿萝拉"]), tool_call(["买 阿萝拉"], id="t2"), text("买好了。")])
    out = Translator(s, client=fake).handle("买了个阿萝拉")
    first_result = fake.requests[1]["messages"][-1]["content"][0]["content"]
    assert "✗" in first_result and len(s.state.bench) == 1 and out.endswith("买好了。")


def test_repl_routes_commands_directly_and_text_to_llm(capsys):
    from jcc.play import repl

    calls = []
    s = Session()
    repl(s, ["金 30", "我刚才赢了一把"], translator=NS(handle=lambda t: calls.append(t) or "好的"))
    assert s.state.gold == 30 and calls == ["我刚才赢了一把"]
    assert "好的" in capsys.readouterr().out
