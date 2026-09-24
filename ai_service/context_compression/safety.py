from __future__ import annotations

import json
import re
from typing import Any

_SENSITIVE_KEYS = {
    "apikey",
    "key",
    "token",
    "accesstoken",
    "refreshtoken",
    "idtoken",
    "authtoken",
    "bearertoken",
    "password",
    "passwd",
    "secret",
    "clientsecret",
    "accesskey",
    "secretkey",
    "privatekey",
    "authorization",
    "proxyauthorization",
    "cookie",
    "setcookie",
    "auth",
    "authentication",
    "credential",
    "credentials",
    "thinking",
    "reasoning",
    "command",
    "rawcommand",
    "privatepayload",
    "attachments",
}
_QUOTED_KEY = re.compile(r"""(?P<key>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')\s*:\s*""")
_SECRET_PATTERN = re.compile(
    r"(?i)(?:api[_-]?key|token|password|passwd|secret|authorization|cookie)"
    r"\s*[:=]\s*[^\s,;]+"
)
_BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_CREDENTIAL_PATTERN = re.compile(
    r"(?i)\b(?:sk-[A-Za-z0-9_-]{6,}|ghp_[A-Za-z0-9]{6,}|"
    r"xox[baprs]-[A-Za-z0-9-]{6,})\b"
)
_THINKING_PATTERN = re.compile(
    r"(?is)<(?:think|thinking|reasoning)>.*?" r"(?:</(?:think|thinking|reasoning)>|$)"
)
_CODE_PATTERN = re.compile(r"(?s)```.*?(?:```|$)|`[^`]*(?:`|$)")
_COMMAND_PATTERN = re.compile(
    r"(?im)^(?:\$\s*)?(?:sudo\s+)?"
    r"(?:rm|curl|wget|bash|sh|zsh|python|node|npm|uv|git)\b.*$"
)
_ABSOLUTE_PATH_PATTERN = re.compile(
    r"""(?<![\w:/])(?:/(?!/)[^\s,;'"<>]+|[A-Za-z]:[\\/][^\s,;'"<>]+"""
    r"""|\\\\[^\s,;'"<>]+)"""
)
_DECODER = json.JSONDecoder()


def _sensitive_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", key.casefold())
    return (
        normalized in _SENSITIVE_KEYS or normalized.removeprefix("x") in _SENSITIVE_KEYS
    )


def _quoted_assignments(value: str) -> str:
    pieces: list[str] = []
    position = 0
    for match in _QUOTED_KEY.finditer(value):
        if match.start() < position:
            continue
        raw_key = match["key"]
        try:
            key = json.loads(raw_key if raw_key[0] == '"' else f'"{raw_key[1:-1]}"')
        except ValueError:
            continue
        if not isinstance(key, str) or not _sensitive_key(key):
            continue
        start = match.end()
        try:
            _, end = _DECODER.raw_decode(value, start)
        except ValueError:
            # 残缺或非 JSON 值无法确定边界时，保护余下整行。
            end = value.find("\n", start)
            if end < 0:
                end = len(value)
        pieces.append(value[position:start])
        pieces.append('"[已脱敏]"')
        position = end
    pieces.append(value[position:])
    return "".join(pieces)


def _plain_text(value: str) -> str:
    value = _quoted_assignments(value)
    value = _SECRET_PATTERN.sub(
        lambda match: re.split(r"[:=]", match.group(0), maxsplit=1)[0] + "=[已脱敏]",
        value,
    )
    value = _BEARER_PATTERN.sub("Bearer [已脱敏]", value)
    value = _CREDENTIAL_PATTERN.sub("[凭据已脱敏]", value)
    value = _THINKING_PATTERN.sub("[Thinking 已排除]", value)
    value = _CODE_PATTERN.sub("[代码或命令已隐藏]", value)
    value = _COMMAND_PATTERN.sub("[命令已隐藏]", value)
    return _ABSOLUTE_PATH_PATTERN.sub("[工作区路径已隐藏]", value)


def _replace_known(value: str, known_secrets: tuple[str, ...]) -> str:
    for secret in known_secrets:
        if secret:
            value = value.replace(secret, "[凭据已脱敏]")
    return value


def _json_value(value: Any, depth: int, known_secrets: tuple[str, ...]) -> Any:
    if depth > 32:
        raise ValueError("脱敏内容嵌套超过上限。")
    if isinstance(value, dict):
        credential_pair = any(
            label.casefold() in {"name", "key", "header"}
            and isinstance(item, str)
            and _sensitive_key(item)
            for label, item in value.items()
        )
        return {
            _plain_text(_replace_known(key, known_secrets)): (
                "[已脱敏]"
                if _sensitive_key(key)
                or (credential_pair and key.casefold() in {"value", "values"})
                else _json_value(item, depth + 1, known_secrets)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], str) and _sensitive_key(value[0]):
            return [_replace_known(value[0], known_secrets), "[已脱敏]"]
        return [_json_value(item, depth + 1, known_secrets) for item in value]
    if isinstance(value, str):
        return _text(value, depth + 1, known_secrets)
    return value


def _text(value: str, depth: int, known_secrets: tuple[str, ...]) -> str:
    if depth > 32:
        raise ValueError("脱敏内容嵌套超过上限。")
    value = _replace_known(value, known_secrets)
    try:
        parsed = json.loads(value)
    except ValueError:
        pass
    else:
        return json.dumps(
            _json_value(parsed, depth + 1, known_secrets), ensure_ascii=False
        )
    pieces: list[str] = []
    position = 0
    attempts = 0
    for match in re.finditer(r"[\[{]", value):
        if match.start() < position:
            continue
        attempts += 1
        if attempts > 128:
            raise ValueError("脱敏内容片段超过上限。")
        try:
            parsed, end = _DECODER.raw_decode(value, match.start())
        except ValueError:
            continue
        pieces.append(_plain_text(value[position : match.start()]))
        pieces.append(
            json.dumps(
                _json_value(parsed, depth + 1, known_secrets), ensure_ascii=False
            )
        )
        position = end
    pieces.append(_plain_text(value[position:]))
    return "".join(pieces)


def sanitize_text(value: str, *, known_secrets: tuple[str, ...] = ()) -> str:
    try:
        return _replace_known(_text(value, 0, known_secrets), known_secrets)
    except (ValueError, RecursionError):
        return "[内容已保护]"
