import fnmatch
import os
import re
from dataclasses import dataclass
from pathlib import PurePath
from typing import Literal

from schemas import PermissionRuleInternalIn

PermissionDecision = Literal["allow", "ask", "deny"]
ToolApprovalMode = Literal["ask", "auto", "yolo"]

READ_ONLY_TOOLS = frozenset(
    {
        "bash_output",
        "wait",
        "read_file",
        "readonly_subtask",
        "delegate_tasks",
        "load_skill",
        "read_skill_resource",
        "mcp_read_resource",
        "mcp_get_prompt",
    }
)
FILE_WRITE_TOOLS = frozenset({"write_file", "edit_file"})

_BUILTIN_DENY_PATTERNS = (
    re.compile(r"(^|[;&|]\s*)(sudo|su)(\s|$)"),
    re.compile(r"(^|[;&|]\s*)rm\s+(?:-[^\s]*r[^\s]*f|-[^\s]*f[^\s]*r)\s+/(?:\s|$)"),
    re.compile(r"(^|[;&|]\s*)(shutdown|reboot)(\s|$)"),
    re.compile(r"(^|[;&|]\s*)(launchctl|security)(\s|$)"),
    re.compile(r"(^|[;&|]\s*)(ssh|scp)(\s|$)"),
    re.compile(r"(^|[;&|]\s*)rsync\b[^\n]*(?:\w+@[^:]+:|\w+:/{1,2})"),
    re.compile(r"\b(curl|wget)\b[^\n|]*\|\s*(?:/bin/)?(?:ba|z|k)?sh\b"),
)

_BUILTIN_ASK_PATTERNS = (
    re.compile(r"(^|[;&|]\s*)(rm|mv|cp)(\s|$)"),
    re.compile(r"(^|[;&|]\s*)git\s+(push|reset|clean)(\s|$)"),
    re.compile(r"(^|[;&|]\s*)npm\s+(?:--?[^\s]+\s+)*install(\s|$)"),
    re.compile(r"(^|[;&|]\s*)(pip|pip3|python\s+-m\s+pip)\s+install(\s|$)"),
)

_SENSITIVE_FILE_PATTERNS = (
    re.compile(r"(^|/)\.env(?:\..*)?$", re.IGNORECASE),
    re.compile(r"\.(?:pem|key)$", re.IGNORECASE),
    re.compile(r"(^|/)id_rsa(?:\..*)?$", re.IGNORECASE),
    re.compile(r"(^|/)[^/]*(?:credential|secret|token)[^/]*$", re.IGNORECASE),
)


@dataclass(frozen=True)
class PermissionResult:
    decision: PermissionDecision
    source: str


def decide_tool_permission(
    *,
    tool_name: str,
    subject: str,
    mode: ToolApprovalMode,
    rules: list[PermissionRuleInternalIn],
) -> PermissionResult:
    builtin_deny = tool_name == "bash" and _matches_any(_BUILTIN_DENY_PATTERNS, subject)
    if tool_name in {"read_file", *FILE_WRITE_TOOLS}:
        builtin_deny = builtin_deny or _is_denied_file_subject(subject)
    if builtin_deny:
        return PermissionResult("deny", "builtin_deny")

    matching_decisions = {
        rule.decision
        for rule in rules
        if rule.tool_name == tool_name and _rule_matches(rule, subject)
    }
    if "deny" in matching_decisions:
        return PermissionResult("deny", "user_deny")

    sensitive_file_ask = tool_name in FILE_WRITE_TOOLS and _matches_any(
        _SENSITIVE_FILE_PATTERNS,
        subject,
    )
    if sensitive_file_ask:
        return PermissionResult("ask", "builtin_ask")

    builtin_command_ask = tool_name == "bash" and _matches_any(
        _BUILTIN_ASK_PATTERNS,
        subject,
    )
    if builtin_command_ask and mode != "yolo":
        return PermissionResult("ask", "builtin_ask")

    for decision in ("ask", "allow"):
        if decision in matching_decisions:
            return PermissionResult(decision, f"user_{decision}")

    if tool_name in READ_ONLY_TOOLS:
        return PermissionResult("allow", "read_only")

    if mode == "yolo":
        return PermissionResult("allow", "mode_yolo")
    if mode == "auto" and tool_name in FILE_WRITE_TOOLS:
        return PermissionResult("allow", "mode_auto")
    return PermissionResult("ask", f"mode_{mode}")


def decide_mcp_tool_permission(
    *,
    tool_name: str,
    subject: str,
    mode: ToolApprovalMode,
    rules: list[PermissionRuleInternalIn],
    read_only: bool,
    destructive: bool,
) -> PermissionResult:
    """MCP annotation 只参与风险分类，不能覆盖用户 deny 或 destructive ask。"""

    matching_decisions = {
        rule.decision
        for rule in rules
        if rule.tool_name == tool_name and _rule_matches(rule, subject)
    }
    if "deny" in matching_decisions:
        return PermissionResult("deny", "user_deny")
    if destructive:
        return PermissionResult("ask", "builtin_ask")
    for decision in ("ask", "allow"):
        if decision in matching_decisions:
            return PermissionResult(decision, f"user_{decision}")
    if mode == "ask":
        return PermissionResult("ask", "mode_ask")
    if read_only:
        return PermissionResult("allow", "mcp_read_only")
    if mode == "yolo":
        return PermissionResult("allow", "mode_yolo")
    return PermissionResult("ask", "mode_auto")


def _matches_any(patterns: tuple[re.Pattern[str], ...], subject: str) -> bool:
    return any(pattern.search(subject) is not None for pattern in patterns)


def _rule_matches(rule: PermissionRuleInternalIn, subject: str) -> bool:
    if rule.match_type == "literal":
        return subject == rule.subject
    return fnmatch.fnmatchcase(subject, rule.subject)


def _is_denied_file_subject(subject: str) -> bool:
    if not subject or os.path.isabs(subject):
        return True
    parts = tuple(part.casefold() for part in PurePath(subject).parts)
    if any(part in {"", ".", "..", ".ssh", ".gnupg", ".data"} for part in parts):
        return True
    return any(
        parts[index : index + 2] == (".git", "hooks")
        for index in range(max(0, len(parts) - 1))
    )
