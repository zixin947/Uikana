"""Agent 中途提问：解析内核的提问请求，核对用户回答。

内核通过 `_uikana.local/session/ask` 一次发来全部问题，回答原样转回内核，
内核会再按同样的规则核对一遍。
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from app.errors import ApiError
from app.schemas.agent_runtime import (
    AgentQuestionOut,
    QuestionAnswerIn,
    QuestionItemOut,
    QuestionOptionOut,
)
from app.store import JsonObject, now_ms

ASK_METHOD = "_uikana.local/session/ask"
# 用户可能离开一阵再回来作答，超时后按跳过处理，Agent 停下来等下一条消息。
QUESTION_TIMEOUT = 30 * 60
_MAX_QUESTIONS = 8
_MAX_OPTIONS = 8


@dataclass
class PendingQuestion:
    item: AgentQuestionOut
    reply: asyncio.Future[list[QuestionAnswerIn]]


def _clip(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def parse_question(
    run_id: UUID,
    conversation_id: str,
    params: JsonObject,
    redact: Callable[[str], str] = lambda text: text,
) -> AgentQuestionOut | None:
    """格式不对的请求返回 None，由调用方按跳过答复内核。"""
    raw = params.get("questions")
    if not isinstance(raw, list) or not 0 < len(raw) <= _MAX_QUESTIONS:
        return None
    items: list[QuestionItemOut] = []
    for entry in raw:
        if not isinstance(entry, dict):
            return None
        question_id = _clip(entry.get("id"), 64)
        options = entry.get("options")
        if (
            not question_id
            or any(item.id == question_id for item in items)
            or not isinstance(options, list)
            or not 0 < len(options) <= _MAX_OPTIONS
        ):
            return None
        parsed: list[QuestionOptionOut] = []
        for option in options:
            # 标签原样回传给内核核对，不做截断或改写。
            label = option.get("label") if isinstance(option, dict) else None
            if (
                not isinstance(label, str)
                or not label.strip()
                or len(label) > 500
                or any(item.label == label for item in parsed)
            ):
                return None
            parsed.append(
                QuestionOptionOut(
                    label=label,
                    description=redact(_clip(option.get("description"), 1000)),
                )
            )
        items.append(
            QuestionItemOut(
                id=question_id,
                header=redact(_clip(entry.get("header"), 200)),
                question=redact(_clip(entry.get("question"), 4000)),
                options=parsed,
                multiSelect=entry.get("multiSelect") is True,
            )
        )
    return AgentQuestionOut(
        id=uuid4(),
        runId=run_id,
        conversationId=conversation_id,
        questions=items,
        status="pending",
        createdAt=now_ms(),
        resolvedAt=None,
    )


def check_answers(
    item: AgentQuestionOut, answers: list[QuestionAnswerIn]
) -> list[QuestionAnswerIn]:
    """与内核相同的规则：选项必须来自题目，单选题只能有一个回答。"""
    questions = {question.id: question for question in item.questions}
    seen: set[str] = set()
    cleaned: list[QuestionAnswerIn] = []
    for answer in answers:
        question = questions.get(answer.question_id)
        labels = {option.label for option in question.options} if question else set()
        other = answer.other.strip()
        if (
            question is None
            or answer.question_id in seen
            or len(set(answer.selected)) != len(answer.selected)
            or not set(answer.selected) <= labels
            or (
                not question.multi_select
                and len(answer.selected) + (1 if other else 0) > 1
            )
        ):
            raise ApiError(422, "question_answer_invalid", "回答与问题不符。")
        seen.add(answer.question_id)
        if answer.selected or other:
            cleaned.append(
                QuestionAnswerIn(
                    questionId=answer.question_id,
                    selected=answer.selected,
                    other=other,
                )
            )
    return cleaned


def kernel_reply(answers: list[QuestionAnswerIn]) -> JsonObject:
    if not answers:
        return {"outcome": "dismissed"}
    return {
        "outcome": "answered",
        "answers": [answer.model_dump(by_alias=True) for answer in answers],
    }
