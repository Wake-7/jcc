"""自然语言输入：用大白话描述这回合发生了什么，大模型翻译成跟打模式的命令并执行。

    python -m jcc play --llm

例如输入"商店两个阿萝拉一个安妮，买了阿萝拉，卖掉牛头，这回合赢了"，大模型会调用
`run_commands(["店 阿萝拉 阿萝拉 安妮 - -", "买 阿萝拉", "卖 阿利斯塔", "过 胜"])`，
看到执行结果后用一两句话汇报；局面、计算和建议全部由引擎给出，大模型只负责翻译和转述。

需要 `pip install anthropic`，以及 Anthropic 的登录（`ant auth login`）或 ANTHROPIC_API_KEY。
模型用环境变量 JCC_LLM_MODEL 指定（默认 claude-opus-5-5），思考深度用 JCC_LLM_EFFORT（默认 low，越低越快）。
"""

from __future__ import annotations

import os

from .play import ALIASES, Session
from .play import __doc__ as PLAY_DOC

MODEL = os.environ.get("JCC_LLM_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("JCC_LLM_EFFORT", "low")
MAX_STEPS = 4  # 一次输入最多几轮"执行命令 → 看结果"

SYSTEM = f"""你是《金铲铲之战》跟打助手的输入员。玩家在对局中用口语描述这回合发生了什么（可能来自语音识别，有错字、同音字），
你把它翻译成跟打程序的命令，用 run_commands 工具执行，然后用中文简短汇报。

命令说明（来自程序自带的帮助）：
{PLAY_DOC.split("命令", 1)[1]}

要点：
- 一行一条命令，参数用空格分开。棋子、装备、海克斯尽量写标准中文名；拿不准的名字（同音字、俗称、拼音）原样写，程序会按拼音和俗称匹配，匹配不上会报错。
- "商店里有……"用"店"，不足 5 个用 - 补齐；"买了/拿了"用"买"；"卖了"用"卖"；"赢了/输了"并进入下一回合用"过 胜"/"过 败"。
- 玩家问"怎么办""该干嘛""D 不 D""选哪个"等，或者刚录完新商店、海克斯三选一时，执行"建议"。
- 程序报错（以 ✗ 开头）时该条命令整条没有生效：报错里有"是不是：X"时，挑读音最接近玩家原话的 X 改正后重新执行；
  没有候选就把这条去掉、其余照常执行，并告诉玩家哪个名字没听懂。不要因为一个名字没认出来就放弃整件事。
- 玩家说的话和局面明显矛盾（比如钱不够还说买了）时，按程序的报错处理，不要自己改金币。
- 不要自己出主意。所有建议都来自"建议"命令的输出：它按顺序列出这回合的操作（买牌、卖牌、升不升级、D 不 D、合装备、选海克斯）。
  玩家只想知道每一步做什么：汇报时按顺序简短复述这些操作，不谈阵容；输出里提示要先录什么（商店、三选一）时，告诉玩家补上。
  玩家问"为什么"时才执行"详细"，转述里面的理由。
- 玩家问的问题，如果建议输出里没有答案（比如问选哪个海克斯，但三选一还没录进去），说明缺什么，不要拿别的内容凑数。
- 汇报要短，玩家在打游戏：一两句话，不复述执行过的命令。
"""

TOOLS = [{
    "name": "run_commands",
    "description": "按顺序执行跟打程序的命令（每条一行，如 \"店 阿萝拉 牛头 - 安妮 伊泽瑞尔\"、\"买 阿萝拉\"、\"过 胜\"、\"建议\"），"
                   "返回每条命令的输出。以 ✗ 开头的输出表示该条命令出错、没有生效。",
    "input_schema": {
        "type": "object",
        "properties": {"commands": {"type": "array", "items": {"type": "string"}, "description": "要执行的命令，按顺序"}},
        "required": ["commands"],
        "additionalProperties": False,
    },
    "strict": True,
}]

# 第一个词是这些时，整行直接交给程序，不经过大模型
COMMANDS = set(ALIASES) | set(ALIASES.values()) | {
    "店", "买", "卖", "上", "下", "场", "备", "删", "金", "血", "级", "连", "散", "散+", "装", "海", "选", "敌",
    "解锁", "回合", "过", "存", "读", "题", "撤", "看", "建议", "帮助"}


def is_command(line: str) -> bool:
    parts = line.split()
    return bool(parts) and (parts[0] in COMMANDS or parts[0].lower() in COMMANDS)


class Translator:
    """把一句话交给大模型，让它调用 run_commands 操作 session。client 可以换成测试用的假客户端。"""

    def __init__(self, session: Session, client=None, model: str = MODEL, effort: str = EFFORT):
        if client is None:
            import anthropic

            client = anthropic.Anthropic()
        self.session, self.client, self.model, self.effort = session, client, model, effort

    def _run(self, commands: list[str], log: list[str]) -> str:
        outs = []
        for c in commands:
            out = self.session.execute(c)
            quiet = c.split()[0] in ("建议", "a", "详细", "a+", "看", "s") if c.split() else True
            if c.split() and c.split()[0] in ("建议", "a", "详细", "a+"):
                self.last_advice = out
            log.append(f"  > {c}" + ("" if quiet else "".join(f"\n    {x}" for x in out.splitlines())))
            outs.append(f"> {c}\n{out}")
        return "\n".join(outs)

    def handle(self, text: str) -> str:
        """返回给玩家看的文字：执行过的命令和结果 + 大模型的汇报（"建议"的完整输出单独列出）。"""
        log: list[str] = []
        self.last_advice = None
        messages = [{"role": "user", "content": f"当前局面：\n{self.session.show()}\n\n玩家说：{text}"}]
        reply = ""
        for _ in range(MAX_STEPS):
            resp = self.client.beta.messages.create(
                model=self.model,
                max_tokens=4000,
                system=SYSTEM,
                tools=TOOLS,
                messages=messages,
                output_config={"effort": self.effort},
                cache_control={"type": "ephemeral"},  # 系统提示和工具说明每次都一样，缓存后更快更便宜
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",  # 模型拒答时由服务端换模型重试
            )
            if resp.stop_reason == "refusal":
                reply = "（大模型拒绝处理这句话，请换个说法或直接输入命令）"
                break
            messages.append({"role": "assistant", "content": resp.content})
            uses = [b for b in resp.content if b.type == "tool_use"]
            reply = "".join(b.text for b in resp.content if b.type == "text").strip()
            if resp.stop_reason != "tool_use" or not uses:
                break
            results = []
            for b in uses:
                cmds = [c for c in (b.input or {}).get("commands", []) if isinstance(c, str) and c.strip()]
                out = self._run(cmds, log)
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": out or "（没有命令）"})
            messages.append({"role": "user", "content": results})
        else:
            reply = reply or "（处理步数用完，请检查上面的执行结果）"
        parts = []
        if log:
            parts.append("执行：\n" + "\n".join(log))
        if self.last_advice:
            parts.append(self.last_advice)
        if reply:
            parts.append(reply)
        return "\n".join(parts)


GEMINI_MODEL = os.environ.get("JCC_GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


class GeminiTranslator(Translator):
    """同 Translator，但走 Gemini 的 OpenAI 兼容接口。需要 pip install openai 和环境变量 GEMINI_API_KEY。"""

    def __init__(self, session: Session, client=None, model: str = GEMINI_MODEL):
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=os.environ["GEMINI_API_KEY"], base_url=GEMINI_BASE_URL)
        self.session, self.client, self.model = session, client, model
        self.tools = [{"type": "function", "function": {
            "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in TOOLS]

    def handle(self, text: str) -> str:
        import json

        log: list[str] = []
        self.last_advice = None
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": f"当前局面：\n{self.session.show()}\n\n玩家说：{text}"}]
        reply = ""
        for _ in range(MAX_STEPS):
            resp = self.client.chat.completions.create(model=self.model, messages=messages, tools=self.tools)
            msg = resp.choices[0].message
            reply = (msg.content or "").strip()
            calls = msg.tool_calls or []
            messages.append(msg.model_dump(exclude_none=True))
            if not calls:
                break
            for c in calls:
                try:
                    cmds = json.loads(c.function.arguments or "{}").get("commands", [])
                except json.JSONDecodeError:
                    cmds = []
                cmds = [x for x in cmds if isinstance(x, str) and x.strip()]
                out = self._run(cmds, log)
                messages.append({"role": "tool", "tool_call_id": c.id, "content": out or "（没有命令）"})
        else:
            reply = reply or "（处理步数用完，请检查上面的执行结果）"
        parts = []
        if log:
            parts.append("执行：\n" + "\n".join(log))
        if self.last_advice:
            parts.append(self.last_advice)
        if reply:
            parts.append(reply)
        return "\n".join(parts)


def make_translator(session: Session):
    """有 GEMINI_API_KEY 就用 Gemini，否则用 Anthropic。"""
    if not os.environ.get("GEMINI_API_KEY") and os.name == "nt":
        # setx 之后没重开的窗口读不到，直接从注册表（用户环境变量）取
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                os.environ["GEMINI_API_KEY"] = winreg.QueryValueEx(k, "GEMINI_API_KEY")[0]
        except OSError:
            pass
    if os.environ.get("GEMINI_API_KEY"):
        return GeminiTranslator(session)
    return Translator(session)
