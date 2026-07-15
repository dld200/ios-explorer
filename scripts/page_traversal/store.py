"""新页面遍历 CLI 的独立持久化层。"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Optional


class TraversalStore:
    def __init__(self, session_id: str, state_root: Path) -> None:
        self.session_id = session_id
        self.dir = state_root / session_id
        self.screenshots_dir = self.dir / "screenshots"
        self.trees_dir = self.dir / "trees"
        self.docs_dir = self.dir / "docs"
        self.debug_dir = self.dir / "debug"
        for path in (self.dir, self.screenshots_dir, self.trees_dir, self.docs_dir, self.debug_dir):
            path.mkdir(parents=True, exist_ok=True)
        # Session 数据不落在工作区，并限制为当前用户可访问。
        self.dir.chmod(0o700)

        self.state_path = self.dir / "state.json"
        self.pages_path = self.dir / "pages.json"
        self.edges_path = self.dir / "edges.json"
        self.history_path = self.dir / "history.json"
        self.decisions_path = self.dir / "decisions.json"
        self.control_relations_path = self.dir / "control_relations.json"
        self.observation_path = self.dir / "current_observation.json"
        self.pending_path = self.dir / "pending_request.json"
        self.answer_path = self.dir / "answer.json"
        self.action_log_path = self.dir / "action_log.jsonl"

        self.state: Dict[str, Any] = self.read_json(self.state_path) or {
            "protocol_version": 6,
            "status": "running",
            "request_counter": 0,
            "observation_counter": 0,
            "next_page_ordinal": 1,
            "root_page_id": None,
            "current_page_id": None,
            "pending_transition": None,
        }
        self.pages: Dict[str, Dict[str, Any]] = self.read_json(self.pages_path) or {}
        self.edges = self.read_json(self.edges_path) or []
        self.history = self.read_json(self.history_path) or []
        self.decisions = self.read_json(self.decisions_path) or []
        # 只保留“动作使控件出现”的关系；兼容清理旧版本的 hides 字段和 hides-only 记录。
        self.control_relations = []
        for relation in self.read_json(self.control_relations_path) or []:
            if relation.get("reveals"):
                self.control_relations.append({key: value for key, value in relation.items() if key != "hides"})

    def save(self) -> None:
        self.write_json(self.state_path, self.state)
        self.write_json(self.pages_path, self.pages)
        self.write_json(self.edges_path, self.edges)
        self.write_json(self.history_path, self.history)
        self.write_json(self.decisions_path, self.decisions)
        self.write_json(self.control_relations_path, self.control_relations)

    def next_request_id(self) -> str:
        self.state["request_counter"] = int(self.state.get("request_counter") or 0) + 1
        return "req_%04d" % self.state["request_counter"]

    def next_observation_id(self) -> str:
        self.state["observation_counter"] = int(self.state.get("observation_counter") or 0) + 1
        return "observation_%04d" % self.state["observation_counter"]

    def next_page_id(self) -> str:
        ordinal = int(self.state.get("next_page_ordinal") or 1)
        self.state["next_page_ordinal"] = ordinal + 1
        return "page_%03d" % ordinal

    def write_pending(self, request: Dict[str, Any]) -> None:
        self.write_json(self.pending_path, request)
        self._debug_write("%s.request.json" % request["request_id"], request)
        screenshot = request.get("payload", {}).get("screenshot")
        if isinstance(screenshot, str):
            source = self.dir / screenshot
            if source.is_file():
                shutil.copyfile(source, self._debug_path("%s.%s" % (request["request_id"], source.name)))

    def read_pending(self) -> Optional[Dict[str, Any]]:
        return self.read_json(self.pending_path)

    def read_answer(self) -> Optional[Dict[str, Any]]:
        return self.read_json(self.answer_path)

    def archive_answer(self, request_id: str, answer: Dict[str, Any]) -> None:
        self._debug_write("%s.answer.json" % request_id, answer)

    def clear_exchange(self) -> None:
        for path in (self.pending_path, self.answer_path):
            if path.exists():
                path.unlink()

    def save_observation(self, observation: Dict[str, Any]) -> None:
        self.write_json(self.observation_path, observation)

    def load_observation(self) -> Optional[Dict[str, Any]]:
        return self.read_json(self.observation_path)

    def log_action(self, entry: Dict[str, Any]) -> None:
        with self.action_log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(entry, ts=round(time.time(), 3)), ensure_ascii=False) + "\n")

    def save_capture(self, capture_id: str, screenshot: bytes, source_xml: str) -> Dict[str, str]:
        screenshot_name = "%s.png" % capture_id
        tree_name = "%s.xml" % capture_id
        (self.screenshots_dir / screenshot_name).write_bytes(screenshot)
        if source_xml:
            (self.trees_dir / tree_name).write_text(source_xml, encoding="utf-8")
        return {"screenshot": "screenshots/%s" % screenshot_name, "tree": "trees/%s" % tree_name}

    def _debug_write(self, filename: str, data: Any) -> None:
        self.write_json(self._debug_path(filename), data)

    def _debug_path(self, filename: str) -> Path:
        path = self.debug_dir / filename
        stem, suffix = path.stem, path.suffix
        counter = 2
        while path.exists():
            path = self.debug_dir / ("%s_%d%s" % (stem, counter, suffix))
            counter += 1
        return path

    @staticmethod
    def read_json(path: Path) -> Any:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def write_json(path: Path, data: Any) -> None:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
