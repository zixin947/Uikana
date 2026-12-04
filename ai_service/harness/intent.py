"""从用户原文和已确认计划提取本次运行的验收要求。"""

import hashlib
import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from harness.protocol import SourceInputInternalIn

CONFIRMED_PLAN_PREFIX = (
    "用户已经确认以下计划。本轮必须按该计划执行；如计划与当前上下文冲突，"
    "先说明冲突并请求用户确认，不要擅自扩大范围。\n\n"
)


SourceIntent = Literal["confirmed_answer", "execution", "unknown"]


def requests_execution(content: str) -> bool:
    """只作正向执行检测；False 不授予答疑豁免，也不解析或授权命令。"""
    chinese = re.compile(
        r"^(?:(?:然后|接着|首先|最后|现在|立即|立刻|马上|先|再|请你|请|你|"
        r"务必|实际|真正|直接|我希望你|我需要你|帮我|帮忙|麻烦你|麻烦|劳驾|"
        r"能否|能不能|可以|可否|可不可以)\s*)*"
        r"(?:运行|执行|启动|安装|修复|修改|写入|删除|构建|编译|部署)\s*(?P<target>.*)$"
    )
    english = re.compile(
        r"^(?:(?:please|kindly|now|first|then|next|also|actually|directly)\s+|"
        r"(?:can|could|would|will)\s+you\s+|"
        r"i\s+(?:want|need)\s+you\s+to\s+|"
        r"i(?:'d|\s+would)?\s+like\s+you\s+to\s+|"
        r"(?:go\s+ahead\s+and|make\s+sure\s+to|help\s+me)\s+)*"
        r"(?:run|execute|start|install|fix|edit|write|delete|build|compile|deploy|test)"
        r"\b\s*(?P<target>.*)$",
        re.IGNORECASE,
    )
    for clause in re.split(r"[\n。！？!?；;，,]|\.(?=\s|$)", content):
        clause = re.sub(r"^\s*(?:[-*]|\d+[.)、])?\s*", "", clause).strip()
        match = chinese.match(clause) or english.match(clause)
        if match is None:
            continue
        target = match["target"].strip()
        if re.match(r"(?:nothing\b|no\s+commands?\b)", target, re.IGNORECASE):
            continue
        # “运行某命令的语法是什么”是答疑，不是请宿主实际执行。
        if re.search(
            r"的(?:语法|含义|作用|用法|方法|步骤)(?:是|有)?(?:什么|哪些)|是什么意思",
            target,
        ):
            continue
        return True
    return False


def _quoted_scope(content: str) -> str | None:
    pairs = {"“": "”", "‘": "’", '"': '"', "'": "'", "`": "`"}
    result: list[str] = []
    index = 0
    while index < len(content):
        char = content[index]
        if char not in pairs or (
            char == "'" and index > 0 and content[index - 1].isalnum()
        ):
            result.append(char)
            index += 1
            continue
        delimiter = "```" if content.startswith("```", index) else char
        closing = "```" if delimiter == "```" else pairs[char]
        end = content.find(closing, index + len(delimiter))
        if end == -1:
            return None
        result.append(" __quoted__ ")
        index = end + len(closing)
    return "".join(result)


def _answer_clause(clause: str) -> bool:
    # 只接受完整的有界信息请求。未覆盖的复杂答疑保留 unknown，而非猜测。
    topic = (
        r"(?:[A-Za-z_][A-Za-z0-9_./:-]*(?:\s+--?[A-Za-z0-9_.=-]+)*|"
        r"这个错误|这段代码|测试错误|输出|代码|测试|命令)"
    )
    english_topic = (
        rf"(?:(?:this|the|that)\s+)?{topic}"
        r"(?:\s+(?:error|errors|options|syntax|usage|meaning))?"
    )
    patterns = (
        r"(?:请)?(?:描述(?:一下)?这张图片|读出图片中的文字|这张图片里有什么)",
        r"(?:please\s+)?(?:describe (?:this|the attached) images?"
        r"|what is in this image)",
        r"(?:你好|您好|嗨|谢谢|多谢|再见|早上好|晚上好|hello|hi|thanks|thank you)",
        r"(?:请(?:你)?|能否|可以|能)?\s*(?:介绍(?:一下)?你自己|做个自我介绍)(?:吗)?|你是谁",
        rf"(?:这里)?(?:仅需|只需|只要)(?:解释|说明)\s*{topic}",
        r"who are you|(?:please\s+)?(?:introduce yourself|tell me about yourself)",
        r"(?:它|这个概念)(?:是什么|有什么(?:用|作用)|的原理是什么)",
        rf"(?:请)?(?:只)?(?:解释|说明)\s*(?:运行\s*)?{topic}"
        r"\s*(?:(?:的)?(?:作用|含义|用法|语法|选项|错误|报错|测试错误|工作原理))?"
        r"(?:会做什么)?(?:[：:]\s*为什么这个测试失败)?",
        rf"{topic}\s*(?:是|有)(?:什么|哪些)(?:作用|含义|用法)?",
        rf"(?:如何|怎么)(?:运行|使用)\s*{topic}",
        rf"如何把\s*{topic}\s*跑一遍",
        rf"(?:运行|执行)\s*{topic}\s*的(?:语法|含义|用法|作用)是什么",
        rf"(?:请)?(?:只给|只要|给我|提供)(?:我)?\s*(?:运行\s*)?(?:{topic}\s*的?)?命令",
        rf"(?:请)?(?:不要|别|不|无需|不必)(?:真的|实际)?(?:执行|运行|跑)"
        rf"\s*(?:{topic}|任何命令)?",
        rf"(?:please\s+)?(?:just\s+)?(?:explain|describe)\s+"
        rf"(?:{english_topic}|its options)",
        rf"how\s+(?:do|can)\s+i\s+(?:run|use)\s+{topic}",
        rf"(?:please\s+)?explain how to get\s+{topic}\s+passing",
        rf"(?:please\s+)?show me (?:the|a) command to run\s+{topic}",
        r"(?:please\s+)?give me a command(?: without executing it)?",
        rf"(?:please\s+)?(?:do not|don't|never)\s+(?:run|execute)\s+"
        rf"(?:anything|it|any commands?|{topic})",
        r"(?:please\s+)?run nothing",
        r"without (?:running|executing) (?:anything|it|any commands?)",
        rf"(?:请)?翻译(?:这句话)?[：:]?\s*{topic}",
        rf"(?:please\s+)?translate(?: this sentence)?[：:]?\s*{topic}",
    )
    if any(re.fullmatch(pattern, clause, re.IGNORECASE) for pattern in patterns):
        return True
    definition = re.fullmatch(
        r"(?:(?:请问\s*)?什么是\s*|what (?:is|are) (?:an? |the )?)(.+)",
        clause,
        re.IGNORECASE,
    )
    if definition is None:
        return False
    subject = definition[1].strip()
    # 整个主题必须是术语。仅凭最后一个名词不能证明没有追加执行要求。
    return bool(
        re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_./+#-]*"
            r"|(?:(?:large|small|language|generative|vector|inverted|semantic|"
            r"distributed|relational|message|context|task|AI|agent)\s+){1,4}"
            r"(?:index|model|search|database|"
            r"system|protocol|agent|function|class|framework|algorithm|queue|cache)"
            r"|(?:(?:大|小|语言|向量|倒排|全文|语义|混合|分布式|并发|多模态|"
            r"消息|任务|上下文|关系型|检索|增强|生成)){0,4}"
            r"(?:检索|生成|索引|模型|系统|机制|协议|框架|"
            r"架构|缓存|队列|函数|数据库|算法|向量|组件|接口)",
            subject,
            re.IGNORECASE,
        )
    )


def classify_source_intent(
    content: str, origin: Literal["user", "confirmed_plan"]
) -> SourceIntent:
    if origin == "confirmed_plan":
        return "execution"
    scoped = _quoted_scope(content)
    if scoped is None:
        return "unknown"
    clauses = [
        part.strip()
        for part in re.split(
            r"[\n。！？!?；;，,]|\.(?=\s|$)|但是?|\bbut\b|\band\b",
            scoped,
            flags=re.IGNORECASE,
        )
        if part.strip()
    ]
    if clauses and all(_answer_clause(clause) for clause in clauses):
        return "confirmed_answer"
    if requests_execution(scoped):
        return "execution"
    return "unknown"


def command_identity(command: object, workspace: str, cwd: object = None) -> str | None:
    """仅匹配无 shell 组合语义的字面 argv，不推断命令含义或输出文本。"""
    if not isinstance(command, str) or any(c in command for c in "\n\r;|&<>`$*?{}"):
        return None
    try:
        argv = shlex.split(command)
        if not argv or (cwd is not None and not isinstance(cwd, str)):
            return None
        directory = Path(workspace)
        if isinstance(cwd, str):
            directory = directory / cwd
        value = [argv, str(directory.resolve())]
        return hashlib.sha256(
            json.dumps(value, ensure_ascii=False).encode()
        ).hexdigest()
    except (ValueError, OSError, RuntimeError):
        return None


@dataclass(frozen=True)
class SourceRequirement:
    id: str
    origin: Literal["user", "confirmed_plan"]
    source_id: str
    command_key: str | None = field(repr=False)
    intent: SourceIntent


def source_requirement(
    key: str, origin: Literal["user", "confirmed_plan"], content: str, workspace: str
) -> SourceRequirement:
    digest = hashlib.sha256(content.encode()).hexdigest()
    intent = classify_source_intent(content.strip(), origin)
    match = re.fullmatch(
        r"(?:请(?:你)?\s*)?(?:实际\s*)?(?:运行|执行|run|execute)\s*"
        r"(?:`([^`]+)`|([^，。\n]+))"
        r"(?:[，,]\s*只有真正通过(?:后)?才(?:能)?完成)?[。.]?",
        content.strip(),
        flags=re.IGNORECASE,
    )
    literal = None
    if match:
        literal = match[1] or match[2]
        if not match[1] and not re.match(r"[A-Za-z0-9_./-]", literal):
            literal = None
    command_key = (
        command_identity(literal, workspace) if intent == "execution" else None
    )
    return SourceRequirement(
        f"requirement:{key}:{digest[:24]}",
        origin,
        f"input:{key}:{digest}",
        command_key,
        intent,
    )


def requirements_from_messages(
    messages: list[tuple[str, str]],
    workspace: str,
    source: SourceInputInternalIn | None = None,
) -> tuple[SourceRequirement, ...]:
    sources: list[SourceRequirement] = []
    if source is not None:
        if source.confirmed_plan is not None:
            sources.append(
                source_requirement(
                    "plan", "confirmed_plan", source.confirmed_plan.text, workspace
                )
            )
        if source.user is not None:
            sources.append(
                source_requirement("user", "user", source.user.text, workspace)
            )
        return tuple(sources) or (_missing_source(),)
    last_user = max(
        (index for index, (role, _) in enumerate(messages) if role == "user"),
        default=-1,
    )
    for index, (role, text) in enumerate(messages):
        origin: Literal["user", "confirmed_plan"]
        if role == "system" and text.startswith(CONFIRMED_PLAN_PREFIX):
            origin = "confirmed_plan"
            content = text[len(CONFIRMED_PLAN_PREFIX) :].strip()
        elif index == last_user:
            origin, content = "user", text.strip()
        else:
            continue
        requirement = source_requirement(str(index), origin, content, workspace)
        if origin == "user" and (
            '<uikana-context version="1">' in text or "--- BEGIN LOCAL FILE:" in text
        ):
            # 旧 caller 已组合资料，分隔符只用于拒绝提升来源权限。
            requirement = SourceRequirement(
                requirement.id, origin, requirement.source_id, None, "unknown"
            )
        sources.append(requirement)
    return tuple(sources) or (_missing_source(),)


def _missing_source() -> SourceRequirement:
    return SourceRequirement(
        "requirement:missing", "user", "input:missing", None, "unknown"
    )
