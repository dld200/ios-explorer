"""v6 page_step 协议校验。

只校验 AI 单步回答，不包含判页算法、动作规划或自动遍历策略。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

PROTOCOL_VERSION = 6
REQUEST_TYPE = "page_step"
ACTION_TYPES = {
    "tap",
    "input",
    "long_press",
    "swipe_left",
    "swipe_right",
    "swipe_up",
    "swipe_down",
    "drag",
}


class ProtocolError(ValueError):
    pass


@dataclass(frozen=True)
class PageAnswer:
    is_known: bool
    page_id: Optional[str]
    page_name: str
    description: str


@dataclass(frozen=True)
class ActionAnswer:
    action_type: str
    locator: str
    text: Optional[str]
    target_locator: Optional[str]
    reason: str
    goal: str


@dataclass(frozen=True)
class StepAnswer:
    page: PageAnswer
    known: str
    decision: str
    actions: List[ActionAnswer]
    stop_reason: Optional[str]


def parse_answer(request: Dict[str, Any], data: Dict[str, Any]) -> StepAnswer:
    if not isinstance(data, dict):
        raise ProtocolError("answer 必须是 JSON object")
    if data.get("protocol_version") != PROTOCOL_VERSION:
        raise ProtocolError("protocol_version 必须是 6")
    if data.get("request_id") != request.get("request_id"):
        raise ProtocolError("request_id 必须原样回填")
    if data.get("answer_type") != REQUEST_TYPE:
        raise ProtocolError("answer_type 必须是 page_step")

    payload = _object(data.get("payload"), "payload")
    page_data = _object(payload.get("page"), "payload.page")
    is_known = _boolean(page_data.get("is_known"), "payload.page.is_known")
    page_id = page_data.get("page_id")
    if page_id is not None and not isinstance(page_id, str):
        raise ProtocolError("payload.page.page_id 必须是 string 或 null")
    page_name = _text(page_data.get("page_name"), "payload.page.page_name")
    description = _text(page_data.get("description"), "payload.page.description")
    if is_known and not page_id:
        raise ProtocolError("老页面必须提供 page_id")
    if not is_known and page_id is not None:
        raise ProtocolError("新页面的 page_id 必须是 null")

    known = _text(payload.get("known"), "payload.known")
    decision = payload.get("decision")
    if decision not in {"act", "finish"}:
        raise ProtocolError("payload.decision 必须是 act 或 finish")

    stop_reason = payload.get("stop_reason")
    if stop_reason is not None and not isinstance(stop_reason, str):
        raise ProtocolError("payload.stop_reason 必须是 string 或 null")

    raw_actions = payload.get("actions")
    if not isinstance(raw_actions, list):
        raise ProtocolError("payload.actions 必须是 array")
    actions: List[ActionAnswer] = []
    if decision == "finish":
        if raw_actions:
            raise ProtocolError("finish 时 actions 必须是空数组")
        if not stop_reason or not stop_reason.strip():
            raise ProtocolError("finish 时必须填写 stop_reason")
    else:
        if stop_reason is not None:
            raise ProtocolError("act 时 stop_reason 必须是 null")
        if not raw_actions:
            raise ProtocolError("act 时 actions 至少包含一个动作")
        for index, item in enumerate(raw_actions):
            actions.append(_parse_action(item, "payload.actions[%d]" % index))

    return StepAnswer(
        page=PageAnswer(is_known, page_id, page_name, description),
        known=known,
        decision=decision,
        actions=actions,
        stop_reason=stop_reason,
    )


def _parse_action(value: Any, path: str) -> ActionAnswer:
    raw_action = _object(value, path)
    action_type = raw_action.get("type")
    if action_type not in ACTION_TYPES:
        raise ProtocolError("%s.type 不支持: %s" % (path, action_type))
    locator = _text(raw_action.get("locator"), "%s.locator" % path)
    text = raw_action.get("text")
    target = raw_action.get("target_locator")
    if text is not None and not isinstance(text, str):
        raise ProtocolError("%s.text 必须是 string 或 null" % path)
    if target is not None and not isinstance(target, str):
        raise ProtocolError("%s.target_locator 必须是 string 或 null" % path)
    if action_type == "input" and not text:
        raise ProtocolError("input 动作必须提供 text")
    if action_type == "drag" and not target:
        raise ProtocolError("drag 动作必须提供 target_locator")
    return ActionAnswer(
        action_type=action_type,
        locator=locator,
        text=text,
        target_locator=target,
        reason=_text(raw_action.get("reason"), "%s.reason" % path),
        goal=_text(raw_action.get("goal"), "%s.goal" % path),
    )


def _object(value: Any, path: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise ProtocolError("%s 必须是 object" % path)
    return value


def _text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProtocolError("%s 必须是非空 string" % path)
    return value.strip()


def _boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise ProtocolError("%s 必须是 boolean" % path)
    return value
