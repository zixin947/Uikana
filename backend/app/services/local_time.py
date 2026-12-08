"""Agent 工具的时间读写。模型容易算错毫秒时间戳，工具统一收发本机时间文本。"""

from datetime import datetime

_WEEKDAYS = "一二三四五六日"


def parse_local(value: str) -> int:
    """解析 2026-12-08 09:30 一类的文本，未带时区时按本机时区处理。

    format_local 附带的星期可以原样传回。
    """
    try:
        moment = datetime.fromisoformat(value.partition("周")[0].strip())
    except ValueError as error:
        raise ValueError(f"时间格式应为 YYYY-MM-DD HH:MM：{value[:40]}") from error
    try:
        stamp = int(moment.timestamp() * 1000)
    except (OverflowError, OSError, ValueError) as error:
        raise ValueError("时间超出可用范围。") from error
    if stamp < 0:
        raise ValueError("时间超出可用范围。")
    return stamp


def format_local(value: int) -> str:
    moment = datetime.fromtimestamp(value / 1000)
    return f"{moment:%Y-%m-%d %H:%M} 周{_WEEKDAYS[moment.weekday()]}"


def format_optional(value: int | None) -> str | None:
    return None if value is None else format_local(value)
