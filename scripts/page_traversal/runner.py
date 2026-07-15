"""AI 单步驱动的页面遍历状态机。"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from explorer_core.models import Action, Control
from explorer_core.tree import tree_from_controls

from .docs import generate_docs
from .protocol import ActionAnswer, ProtocolError, StepAnswer, parse_answer

_PREFIX = {
    "button": "btn",
    "cell": "cell",
    "link": "link",
    "tab_bar": "tab",
    "text_field": "input",
    "secure_text_field": "input",
    "text_view": "input",
    "search_field": "search",
    "switch": "switch",
    "slider": "slider",
    "stepper": "stepper",
    "segmented_control": "seg",
    "picker_wheel": "picker",
    "navigation_bar": "nav",
}


class PageTraversal:
    def __init__(self, device, store) -> None:
        self.device = device
        self.store = store

    def run_once(self) -> Dict[str, Any]:
        pending = self.store.read_pending()
        if pending is not None:
            answer_data = self.store.read_answer()
            if answer_data is None:
                return self._need_ai(pending)
            self.store.archive_answer(pending["request_id"], answer_data)
            try:
                answer = parse_answer(pending, answer_data)
                self._validate_against_state(answer)
            except ProtocolError as exc:
                pending["error"] = str(exc)
                self.store.write_pending(pending)
                if self.store.answer_path.exists():
                    self.store.answer_path.unlink()
                return self._need_ai(pending)
            self.store.clear_exchange()
            page_id = self._apply_page(answer)
            if answer.decision == "finish":
                self.store.state["status"] = "completed"
                self.store.state["stop_reason"] = answer.stop_reason
                self.store.save()
                docs = generate_docs(self.store)
                return {
                    "status": "completed",
                    "docs": docs,
                    "functions_input": str(self.store.docs_dir / "functions_input.json"),
                    "functions_output": str(self.store.docs_dir / "functions.md"),
                    "stop_reason": answer.stop_reason,
                }
            self._execute(page_id, answer)
            self._capture_and_request()
            return self._need_ai(self.store.read_pending())

        self.device.launch()
        self._capture_and_request()
        return self._need_ai(self.store.read_pending())

    def inspect_once(self) -> Dict[str, Any]:
        """识别当前已打开页面；接收 AI answer 后结束，不执行动作。"""
        pending = self.store.read_pending()
        if pending is None:
            self._capture_and_request(inspect=True)
            return self._need_ai(self.store.read_pending())

        answer_data = self.store.read_answer()
        if answer_data is None:
            return self._need_ai(pending)
        self.store.archive_answer(pending["request_id"], answer_data)
        try:
            answer = parse_answer(pending, answer_data)
            self._validate_against_state(answer)
        except ProtocolError as exc:
            pending["error"] = str(exc)
            self.store.write_pending(pending)
            if self.store.answer_path.exists():
                self.store.answer_path.unlink()
            return self._need_ai(pending)

        self.store.clear_exchange()
        self.store.state["status"] = "debug_completed"
        self.store.save()
        return {
            "status": "debug_completed",
            "page": {
                "is_known": answer.page.is_known,
                "page_id": answer.page.page_id,
                "page_name": answer.page.page_name,
                "description": answer.page.description,
            },
            "ignored_actions": len(answer.actions),
        }

    def _capture_and_request(self, inspect: bool = False) -> None:
        capture_id = self.store.next_observation_id()
        snapshot = self.device.capture()
        paths = self.store.save_capture(capture_id, self.device.screenshot(), snapshot.source_xml)
        tree, controls = _public_tree(snapshot.controls, snapshot.tree)
        observation = {"capture_id": capture_id, "controls": controls, **paths}
        self.store.save_observation(observation)
        request = {
            "protocol_version": 6,
            "request_id": self.store.next_request_id(),
            "request_type": "page_step",
            "session_id": self.store.session_id,
            "payload": {
                "screenshot": paths["screenshot"],
                "element_tree": tree,
                "known_pages": [self._known_page(page) for page in self.store.pages.values()],
                "last_actions": _public_last_actions(self.store.state.get("pending_transition")),
                **({"mode": "inspect"} if inspect else {}),
            },
            "error": None,
        }
        self.store.state["status"] = "needs_ai"
        self.store.save()
        self.store.write_pending(request)

    def _validate_against_state(self, answer: StepAnswer) -> None:
        page = answer.page
        if page.is_known:
            record = self.store.pages.get(page.page_id or "")
            if record is None:
                raise ProtocolError("page_id 不是 known_pages 中的老页面")
            if record["page_name"] != page.page_name:
                raise ProtocolError("老页面必须复用已有 page_name")
        elif any(item["page_name"] == page.page_name for item in self.store.pages.values()):
            raise ProtocolError("新页面的 page_name 与已有页面重名")
        elif any(
            item.get("description", "").strip() == page.description.strip()
            for item in self.store.pages.values()
            if item.get("description")
        ):
            raise ProtocolError("新页面的 description 与已有页面相同，必须复用已有 page_id")

        if answer.actions:
            observation = self.store.load_observation() or {}
            controls = observation.get("controls") or {}
            for action in answer.actions:
                if action.locator not in controls:
                    raise ProtocolError("未知 locator: %s" % action.locator)
                if action.target_locator and action.target_locator not in controls:
                    raise ProtocolError("未知 target_locator: %s" % action.target_locator)

    def _apply_page(self, answer: StepAnswer) -> str:
        page_answer = answer.page
        if page_answer.is_known:
            page_id = page_answer.page_id or ""
            page = self.store.pages[page_id]
            page["description"] = page_answer.description
            page["visits"] = int(page.get("visits") or 0) + 1
            page["last_seen"] = (self.store.load_observation() or {}).get("screenshot")
        else:
            page_id = self.store.next_page_id()
            observation = self.store.load_observation() or {}
            page = {
                "page_id": page_id,
                "page_name": page_answer.page_name,
                "description": page_answer.description,
                "representative_screenshot": observation.get("screenshot"),
                "first_seen": observation.get("capture_id"),
                "last_seen": observation.get("screenshot"),
                "visits": 1,
            }
            self.store.pages[page_id] = page
            if not self.store.state.get("root_page_id"):
                self.store.state["root_page_id"] = page_id

        transition = self.store.state.get("pending_transition")
        if transition is not None:
            transition["to_page_id"] = page_id
            transition["page_changed"] = transition.get("from_page_id") != page_id
            if not transition["page_changed"]:
                self._commit_control_relations(page_id, transition)
            for action in transition.get("actions", []):
                action.pop("control_delta", None)
            self.store.history.append(transition)
            if transition["page_changed"] and any(
                action.get("status") == "succeeded" for action in transition.get("actions", [])
            ):
                self._add_edge(transition)
            self.store.state["pending_transition"] = None
        self.store.state["current_page_id"] = page_id
        self.store.state["last_known"] = answer.known
        self.store.decisions.append(
            {
                "capture_id": (self.store.load_observation() or {}).get("capture_id"),
                "page_id": page_id,
                "page_name": page_answer.page_name,
                "known": answer.known,
                "decision": answer.decision,
                "stop_reason": answer.stop_reason,
            }
        )
        self.store.save()
        return page_id

    def _execute(self, page_id: str, answer: StepAnswer) -> None:
        results = []
        before_controls = (self.store.load_observation() or {}).get("controls") or {}
        for index, action_answer in enumerate(answer.actions, start=1):
            status, error = "succeeded", None
            try:
                self.device.execute(self._device_action(action_answer))
                self.device.wait(0.5)
            except Exception as exc:
                status, error = "failed", str(exc)
            after_controls, capture_error = self._capture_control_state()
            result = {
                "index": index,
                "type": action_answer.action_type,
                "locator": action_answer.locator,
                "text": action_answer.text,
                "target_locator": action_answer.target_locator,
                "reason": action_answer.reason,
                "goal": action_answer.goal,
                "status": status,
                "error": error,
                "control_delta": _control_delta(before_controls, after_controls) if after_controls is not None else {"reveals": []},
                "capture_error": capture_error,
            }
            results.append(result)
            self.store.log_action({"from_page_id": page_id, "action": result})
            if after_controls is not None:
                before_controls = after_controls
            if status == "failed":
                break
        batch_status = "succeeded" if len(results) == len(answer.actions) and all(item["status"] == "succeeded" for item in results) else "failed"
        transition = {
            "step": len(self.store.history) + 1,
            "from_page_id": page_id,
            "to_page_id": None,
            "page_changed": None,
            "known": answer.known,
            "actions": results,
            "status": batch_status,
        }
        self.store.state["pending_transition"] = transition
        self.store.save()

    def _capture_control_state(self) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        try:
            snapshot = self.device.capture()
            _, controls = _public_tree(snapshot.controls, snapshot.tree)
            return controls, None
        except Exception as exc:
            return None, str(exc)

    def _device_action(self, answer: ActionAnswer) -> Action:
        controls = (self.store.load_observation() or {}).get("controls") or {}
        source = controls[answer.locator]
        target = controls.get(answer.target_locator or "")
        action_type = answer.action_type
        direction = None
        if action_type.startswith("swipe_"):
            direction = action_type.split("_", 1)[1]
            action_type = "swipe"
        return Action(
            action_type=action_type,
            category="other",
            selector=source.get("selector"),
            rect=source.get("rect"),
            direction=direction,
            text=answer.text,
            element_id=answer.locator,
            target_selector=target.get("selector") if target else None,
            target_rect=target.get("rect") if target else None,
            target_element_id=answer.target_locator,
            source="ai",
            note="%s；目标：%s" % (answer.reason, answer.goal),
        )

    def _add_edge(self, transition: Dict[str, Any]) -> None:
        successful_actions = [
            action for action in transition["actions"] if action.get("status") == "succeeded"
        ]
        edge = {
            "from_page_id": transition["from_page_id"],
            "to_page_id": transition["to_page_id"],
            "actions": successful_actions,
        }
        signature = tuple((item["type"], item["locator"]) for item in edge["actions"])
        key = (edge["from_page_id"], edge["to_page_id"], signature)
        for existing in self.store.edges:
            old = (
                existing["from_page_id"],
                existing["to_page_id"],
                tuple((item.get("type"), item.get("locator")) for item in existing.get("actions", [])),
            )
            if old == key:
                return
        self.store.edges.append(edge)

    def _known_page(self, page: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "page_id": page["page_id"],
            "page_name": page["page_name"],
            "description": page.get("description", ""),
            "representative_screenshot": page.get("representative_screenshot"),
            "progress": {
                "attempted_actions": self._attempted_actions(page["page_id"]),
            },
        }

    def _attempted_actions(self, page_id: str) -> List[Dict[str, Any]]:
        attempted = []
        for transition in self.store.history:
            if transition.get("from_page_id") != page_id:
                continue
            for action in transition.get("actions", []):
                attempted.append(
                    {
                        "type": action.get("type"),
                        "locator": action.get("locator"),
                        "status": action.get("status"),
                        "goal": action.get("goal"),
                    }
                )
        return attempted

    def _commit_control_relations(self, page_id: str, transition: Dict[str, Any]) -> None:
        for action in transition.get("actions", []):
            delta = action.get("control_delta") or {}
            if not delta.get("reveals"):
                continue
            relation = {
                "page_id": page_id,
                "trigger": {
                    "type": action.get("type"),
                    "locator": action.get("locator"),
                    "reason": action.get("reason"),
                    "goal": action.get("goal"),
                },
                "reveals": delta.get("reveals") or [],
            }
            key = _relation_key(relation)
            if not any(_relation_key(existing) == key for existing in self.store.control_relations):
                self.store.control_relations.append(relation)

    def _need_ai(self, request: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if request is None:
            raise RuntimeError("pending request missing")
        return {
            "status": "need_ai_input",
            "request_id": request["request_id"],
            "request_type": "page_step",
            "request_path": str(self.store.pending_path),
            "answer_path": str(self.store.answer_path),
            **({"error": request["error"]} if request.get("error") else {}),
        }


def _public_tree(controls: List[Control], tree: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    source_tree = tree or tree_from_controls(controls)
    used: Dict[str, int] = {}
    by_key: Dict[str, str] = {}
    private: Dict[str, Any] = {}
    for control in controls:
        key = control.key()
        if not key:
            continue
        base = _element_id(control.role, control.text)
        used[base] = used.get(base, 0) + 1
        element_id = base if used[base] == 1 else "%s_%d" % (base, used[base])
        by_key[key] = element_id
        private[element_id] = {
            "fingerprint": key,
            "selector": control.selector,
            "rect": control.rect.to_dict(),
            "role": control.role,
            "text": control.text,
        }

    def rewrite(node: Dict[str, Any]) -> Dict[str, Any]:
        result = {key: value for key, value in node.items() if key not in {"key", "children"}}
        key = node.get("key")
        if key in by_key:
            result["id"] = by_key[key]
        children = [rewrite(child) for child in node.get("children") or []]
        if children:
            result["children"] = children
        return result

    return rewrite(source_tree), private


def _element_id(role: str, text: str) -> str:
    prefix = _PREFIX.get(role, re.sub(r"\W+", "_", role.casefold()).strip("_") or "el")
    slug = re.sub(r"\d+", "", (text or "").casefold())
    slug = re.sub(r"[^a-z0-9一-鿿]+", "_", slug).strip("_")[:24].rstrip("_")
    return "%s_%s" % (prefix, slug) if slug else prefix


def _control_delta(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    before_by_fingerprint = {item["fingerprint"]: (locator, item) for locator, item in before.items()}
    after_by_fingerprint = {item["fingerprint"]: (locator, item) for locator, item in after.items()}
    revealed = [
        _public_control(locator, item)
        for fingerprint, (locator, item) in after_by_fingerprint.items()
        if fingerprint not in before_by_fingerprint
    ]
    return {"reveals": revealed}


def _public_control(locator: str, item: Dict[str, Any]) -> Dict[str, Any]:
    return {"locator": locator, "role": item.get("role", ""), "text": item.get("text", "")}


def _relation_key(relation: Dict[str, Any]) -> Tuple[Any, ...]:
    trigger = relation.get("trigger") or {}
    reveals = tuple(sorted(item.get("locator") for item in relation.get("reveals") or []))
    return relation.get("page_id"), trigger.get("type"), trigger.get("locator"), reveals


def _public_last_actions(transition: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if transition is None:
        return None
    return {
        "step": transition.get("step"),
        "from_page_id": transition.get("from_page_id"),
        "status": transition.get("status"),
        "actions": [
            {
                key: action.get(key)
                for key in ("index", "type", "locator", "text", "target_locator", "reason", "goal", "status", "error")
            }
            for action in transition.get("actions", [])
        ],
    }
