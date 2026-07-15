"""基础数据模型：几何、控件、动作、页面/边/拓扑记录。

全部是可序列化的纯数据结构，不做任何 I/O 和设备交互，
tree / page_identity / protocol / traversal / session 都建立在这层之上。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set


def stable_hash(value: Any, length: int = 12) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:length]


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    def center(self) -> Dict[str, float]:
        return {"x": self.x + self.width / 2, "y": self.y + self.height / 2}

    def area(self) -> float:
        return max(self.width, 0) * max(self.height, 0)

    def to_dict(self) -> Dict[str, float]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, data: Dict[str, float]) -> "Rect":
        return cls(x=float(data["x"]), y=float(data["y"]), width=float(data["width"]), height=float(data["height"]))


@dataclass(frozen=True)
class Control:
    """清洗后的单个控件。

    selector 是给 WDA 用的定位方式（{"accessibility_id": ...} 或 {"predicate": ...}），
    不含坐标；rect 只用于手势路径计算和最后兜底，绝不作为主定位。
    """
    role: str
    text: str
    rect: Rect
    selector: Optional[Dict[str, str]] = None
    enabled: bool = True
    visible: bool = True
    selected: bool = False
    raw_type: str = ""

    def key(self) -> Optional[str]:
        """selector 的稳定哈希，作为控件跨捕获的身份；无 selector 的控件没有身份。"""
        return stable_hash(self.selector, length=16) if self.selector else None


@dataclass
class Snapshot:
    """一次屏幕捕获的清洗结果。tree 是给 AI 看的层级视图，source_xml 仅用于落盘调试。"""
    controls: List[Control]
    tree: Optional[Dict[str, Any]] = None
    source_xml: str = ""


# 动作与状态的取值域，协议校验和单测都引用这里，避免多处枚举漂移
ACTION_TYPES = ("tap", "input", "long_press", "swipe", "drag", "edge_back_swipe")
ACTION_CATEGORIES = ("return", "primary", "form", "gesture", "chain", "fix", "other")
ACTION_STATUSES = ("pending", "succeeded", "failed", "skipped", "duplicate")
SWIPE_DIRECTIONS = ("left", "right", "up", "down")


@dataclass
class Action:
    action_type: str
    category: str = "other"
    selector: Optional[Dict[str, str]] = None
    rect: Optional[Dict[str, float]] = None
    direction: Optional[str] = None
    text: Optional[str] = None
    element_id: Optional[str] = None  # 页面内元素 ID（btn_save 等），仅用于日志与协议展示
    # drag 动作的拖拽目标（起点是 selector/rect 定位的元素）
    target_selector: Optional[Dict[str, str]] = None
    target_rect: Optional[Dict[str, float]] = None
    target_element_id: Optional[str] = None
    source: str = "code"  # code | ai
    note: str = ""
    status: str = "pending"
    attempts: int = 0

    def signature(self) -> str:
        return stable_hash(
            {
                "action_type": self.action_type,
                "selector": self.selector,
                "direction": self.direction,
                "text": self.text,
                "target_selector": self.target_selector,
            },
            length=16,
        )

    def describe(self) -> str:
        parts = [self.action_type]
        if self.direction:
            parts.append(self.direction)
        if self.element_id:
            parts.append(self.element_id)
        if self.target_element_id:
            parts.append("-> %s" % self.target_element_id)
        if self.text:
            parts.append(repr(self.text))
        return " ".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "action_type": self.action_type,
            "category": self.category,
            "source": self.source,
            "status": self.status,
            "attempts": self.attempts,
        }
        for key in ("selector", "rect", "direction", "text", "element_id", "target_selector", "target_rect", "target_element_id", "note"):
            value = getattr(self, key)
            if value:
                data[key] = value
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Action":
        return cls(
            action_type=str(data["action_type"]),
            category=str(data.get("category") or "other"),
            selector=data.get("selector"),
            rect=data.get("rect"),
            direction=data.get("direction"),
            text=data.get("text"),
            element_id=data.get("element_id"),
            target_selector=data.get("target_selector"),
            target_rect=data.get("target_rect"),
            target_element_id=data.get("target_element_id"),
            source=str(data.get("source") or "code"),
            note=str(data.get("note") or ""),
            status=str(data.get("status") or "pending"),
            attempts=int(data.get("attempts") or 0),
        )


# 元素 ID 的角色前缀：ID 形如 btn_save / cell_今天 / input_标题，带业务含义，
# 由「前缀_控件文案 slug」构成，页内重名追加 _2/_3。绝不使用 e1/e2 这种无含义编号。
_ID_PREFIX_BY_ROLE = {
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

_ID_SLUG_MAX = 24


def _element_slug(text: str) -> str:
    """控件文案 -> ID 片段：去数字（数量/日期不稳定）、非字母数字汉字转下划线。"""
    slug = re.sub(r"\d+", "", (text or "").casefold())
    slug = re.sub(r"[^a-z0-9一-鿿]+", "_", slug)
    slug = re.sub(r"_+", "_", slug).strip("_")
    return slug[:_ID_SLUG_MAX].rstrip("_")


@dataclass
class ControlRecord:
    """页面里一个已知控件的持久记录。element_id 是 AI 可见的业务化 ID（如 btn_save）。"""
    element_id: str
    selector: Dict[str, str]
    role: str
    text: str = ""
    enabled: bool = True
    # 需要先执行什么动作它才出现/变得可用（如左滑 cell 才出现的 Delete 按钮）
    depends_on: Optional[Dict[str, Any]] = None
    ignored_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "element_id": self.element_id,
            "selector": self.selector,
            "role": self.role,
            "text": self.text,
            "enabled": self.enabled,
        }
        if self.depends_on:
            data["depends_on"] = self.depends_on
        if self.ignored_reason:
            data["ignored_reason"] = self.ignored_reason
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ControlRecord":
        return cls(
            element_id=str(data["element_id"]),
            selector=dict(data["selector"]),
            role=str(data.get("role") or ""),
            text=str(data.get("text") or ""),
            enabled=bool(data.get("enabled", True)),
            depends_on=data.get("depends_on"),
            ignored_reason=data.get("ignored_reason"),
        )


@dataclass
class Edge:
    from_page_id: str
    to_page_id: str
    action_signature: str
    label: str = ""  # 触发动作的可读描述，用于文档
    element_id: Optional[str] = None  # 触发跳转的控件 ID（拓扑图=控件指向图）

    def to_dict(self) -> Dict[str, Any]:
        return {
            "from_page_id": self.from_page_id,
            "to_page_id": self.to_page_id,
            "action_signature": self.action_signature,
            "label": self.label,
            "element_id": self.element_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Edge":
        return cls(
            from_page_id=str(data["from_page_id"]),
            to_page_id=str(data["to_page_id"]),
            action_signature=str(data.get("action_signature") or ""),
            label=str(data.get("label") or ""),
            element_id=data.get("element_id"),
        )


CHAIN_STATUSES = ("pending", "running", "done", "partial", "blocked")

# 功能优先级取值域：5=核心主流程 4=主功能 3=普通功能 2=管理功能 1=低频/非业务功能
FUNCTION_PRIORITIES = (1, 2, 3, 4, 5)
DEFAULT_FUNCTION_PRIORITY = 3


FUNCTION_STATUSES = ("exploring", "completed")


@dataclass
class FunctionRecord:
    """一个跨页面的业务功能（全局注册表条目，编号 F1/F2…）。

    功能不属于某个页面：一条业务流从入口页开始，跨多个页面推进，每个页面上
    延续它的链（ChainRecord.function_id）都归到同一条 FunctionRecord。
    trace 是执行期追加的跨页操作路径，docs 直接用它还原完整链路。
    status 由 AI 显式存档：AI 判断意图已达成（如创建后跳回列表页且新数据可见）时
    在 describe_page 应答里宣告 completed，completion_note 记录判断依据。
    """
    function_id: str
    name: str
    description: str = ""
    priority: int = DEFAULT_FUNCTION_PRIORITY
    status: str = "exploring"  # exploring | completed（AI 确认意图达成后存档）
    completion_note: str = ""  # AI 存档时给的完成依据
    page_ids: List[str] = field(default_factory=list)  # 途经页面（发现顺序，去重）
    trace: List[Dict[str, Any]] = field(default_factory=list)  # [{"page","step","status","note"}]

    def touch_page(self, page_id: str) -> None:
        if page_id not in self.page_ids:
            self.page_ids.append(page_id)

    def complete(self, page_name: str, note: str) -> None:
        """AI 宣告功能意图达成：存档状态 + 依据，并在跨页路径里画上句号。"""
        self.status = "completed"
        self.completion_note = note
        self.trace.append({"page": page_name, "step": "功能完成，存档", "status": "completed", **({"note": note} if note else {})})

    def to_dict(self) -> Dict[str, Any]:
        return {
            "function_id": self.function_id,
            "name": self.name,
            "description": self.description,
            "priority": self.priority,
            "status": self.status,
            "completion_note": self.completion_note,
            "page_ids": list(self.page_ids),
            "trace": list(self.trace),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FunctionRecord":
        return cls(
            function_id=str(data["function_id"]),
            name=str(data.get("name") or data["function_id"]),
            description=str(data.get("description") or ""),
            priority=int(data.get("priority") or DEFAULT_FUNCTION_PRIORITY),
            status=str(data.get("status") or "exploring"),
            completion_note=str(data.get("completion_note") or ""),
            page_ids=[str(item) for item in data.get("page_ids") or []],
            trace=list(data.get("trace") or []),
        )


@dataclass
class ChainRecord:
    """AI 编排的一条业务操作链，是某个功能（function_id）在单个页面上的一段。

    steps 只引用编排时所在页面的元素；链中途跳到新页面时剩余步骤靠 selector 继续定位，
    真正跨页的业务流靠"新页面 describe_page 时用 function_id 延续 + context 数据连续性"衔接。
    """
    chain_id: str
    name: str
    function_id: str = ""  # 归属的全局功能编号（F1/F2…）
    description: str = ""
    main: bool = False  # 主路径：延续当前业务链路的功能，先于辅助链执行
    priority: int = DEFAULT_FUNCTION_PRIORITY  # 继承所属功能的优先级，决定 main 之后的执行顺序
    steps: List[Action] = field(default_factory=list)
    status: str = "pending"
    resume_idx: int = 0
    pending_fixes: List[Action] = field(default_factory=list)  # resolve_stuck 给的修复动作
    note: str = ""

    def is_pending(self) -> bool:
        return self.status in ("pending", "running")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "chain_id": self.chain_id,
            "name": self.name,
            "function_id": self.function_id,
            "description": self.description,
            "main": self.main,
            "priority": self.priority,
            "steps": [step.to_dict() for step in self.steps],
            "status": self.status,
            "resume_idx": self.resume_idx,
            "pending_fixes": [fix.to_dict() for fix in self.pending_fixes],
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ChainRecord":
        return cls(
            chain_id=str(data["chain_id"]),
            name=str(data.get("name") or data["chain_id"]),
            function_id=str(data.get("function_id") or ""),
            description=str(data.get("description") or ""),
            main=bool(data.get("main", False)),
            priority=int(data.get("priority") or DEFAULT_FUNCTION_PRIORITY),
            steps=[Action.from_dict(item) for item in data.get("steps") or []],
            status=str(data.get("status") or "pending"),
            resume_idx=int(data.get("resume_idx") or 0),
            pending_fixes=[Action.from_dict(item) for item in data.get("pending_fixes") or []],
            note=str(data.get("note") or ""),
        )


@dataclass
class PageRecord:
    page_id: str
    name: str
    parent_page_id: Optional[str] = None
    entry_action: Optional[Action] = None
    entry_function_id: Optional[str] = None  # 把本页带出来的功能编号（describe_page 时告知 AI 正在遍历哪个功能）
    signature: Dict[str, Any] = field(default_factory=dict)  # 判页签名，跨进程恢复用
    controls: Dict[str, ControlRecord] = field(default_factory=dict)  # control key -> record
    actions: List[Action] = field(default_factory=list)
    chains: List[ChainRecord] = field(default_factory=list)  # AI 编排的业务操作链
    executed_signatures: Set[str] = field(default_factory=set)
    function_ids: List[str] = field(default_factory=list)  # 本页涉及的功能编号（功能本体在 TopologyState.functions）
    described: bool = False  # AI 是否已 describe_page
    exhausted: bool = False
    screenshot_path: Optional[str] = None

    def new_element_id(self, role: str = "", text: str = "") -> str:
        """生成带业务含义的元素 ID：角色前缀 + 文案 slug（如 btn_save / cell_今天），
        页内重名追加 _2/_3。"""
        prefix = _ID_PREFIX_BY_ROLE.get(role) or _element_slug(role) or "el"
        slug = _element_slug(text)
        base = "%s_%s" % (prefix, slug) if slug else prefix
        existing = {record.element_id for record in self.controls.values()}
        if base not in existing:
            return base
        counter = 2
        while "%s_%d" % (base, counter) in existing:
            counter += 1
        return "%s_%d" % (base, counter)

    def control_by_element_id(self, element_id: str) -> Optional[ControlRecord]:
        for record in self.controls.values():
            if record.element_id == element_id:
                return record
        return None

    def pending_actions(self) -> List[Action]:
        return [action for action in self.actions if action.status == "pending"]

    def pending_chains(self) -> List["ChainRecord"]:
        """主路径链最先，其余按功能优先级降序（稳定排序，同级保持 AI 编排顺序）。"""
        return sorted(
            (chain for chain in self.chains if chain.is_pending()),
            key=lambda chain: (not chain.main, -chain.priority),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "page_id": self.page_id,
            "name": self.name,
            "parent_page_id": self.parent_page_id,
            "entry_action": self.entry_action.to_dict() if self.entry_action else None,
            "entry_function_id": self.entry_function_id,
            "signature": self.signature,
            "controls": {key: record.to_dict() for key, record in self.controls.items()},
            "actions": [action.to_dict() for action in self.actions],
            "chains": [chain.to_dict() for chain in self.chains],
            "executed_signatures": sorted(self.executed_signatures),
            "function_ids": list(self.function_ids),
            "described": self.described,
            "exhausted": self.exhausted,
            "screenshot_path": self.screenshot_path,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PageRecord":
        entry = data.get("entry_action")
        return cls(
            page_id=str(data["page_id"]),
            name=str(data.get("name") or data["page_id"]),
            parent_page_id=data.get("parent_page_id"),
            entry_action=Action.from_dict(entry) if entry else None,
            entry_function_id=data.get("entry_function_id"),
            signature=dict(data.get("signature") or {}),
            controls={key: ControlRecord.from_dict(item) for key, item in (data.get("controls") or {}).items()},
            actions=[Action.from_dict(item) for item in data.get("actions") or []],
            chains=[ChainRecord.from_dict(item) for item in data.get("chains") or []],
            executed_signatures=set(data.get("executed_signatures") or []),
            function_ids=[str(item) for item in data.get("function_ids") or []],
            described=bool(data.get("described", False)),
            exhausted=bool(data.get("exhausted", False)),
            screenshot_path=data.get("screenshot_path"),
        )


@dataclass
class TopologyState:
    app: str = ""
    pages: Dict[str, PageRecord] = field(default_factory=dict)
    edges: List[Edge] = field(default_factory=list)
    root_page_id: Optional[str] = None
    # 全局功能注册表：功能编号（F1/F2…）-> 跨页面的功能记录
    functions: Dict[str, FunctionRecord] = field(default_factory=dict)
    next_function_ordinal: int = 1
    # judge_pages 的 AI 裁决缓存："page_a|page_b"（排序后拼接）-> 是否同页
    identity_overrides: Dict[str, bool] = field(default_factory=dict)
    pending_page_descriptions: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    coverage_reviewed: bool = False

    def register_function(self, name: str, description: str, priority: int) -> FunctionRecord:
        record = FunctionRecord(
            function_id="F%d" % self.next_function_ordinal,
            name=name,
            description=description,
            priority=priority,
        )
        self.next_function_ordinal += 1
        self.functions[record.function_id] = record
        return record

    def add_edge(self, from_page_id: str, to_page_id: str, action: Action) -> None:
        edge = Edge(
            from_page_id,
            to_page_id,
            action.signature(),
            label=action.describe(),
            element_id=action.element_id,
        )
        for existing in self.edges:
            if (existing.from_page_id, existing.to_page_id, existing.action_signature) == (
                edge.from_page_id,
                edge.to_page_id,
                edge.action_signature,
            ):
                return
        self.edges.append(edge)

    def page_names(self) -> List[str]:
        return [page.name for page in self.pages.values()]

    def known_functions_payload(self) -> List[Dict[str, Any]]:
        """给 AI 看的功能注册表摘要（按编号顺序），describe/judge 请求共用。"""
        records = sorted(self.functions.values(), key=lambda item: int(item.function_id.lstrip("F") or 0))
        return [
            {
                "id": record.function_id,
                "name": record.name,
                "priority": record.priority,
                "status": record.status,
                "description": record.description,
            }
            for record in records
        ]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "app": self.app,
            "root_page_id": self.root_page_id,
            "pages": {page_id: page.to_dict() for page_id, page in self.pages.items()},
            "edges": [edge.to_dict() for edge in self.edges],
            "functions": {fid: record.to_dict() for fid, record in self.functions.items()},
            "next_function_ordinal": self.next_function_ordinal,
            "identity_overrides": self.identity_overrides,
            "pending_page_descriptions": self.pending_page_descriptions,
            "coverage_reviewed": self.coverage_reviewed,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TopologyState":
        return cls(
            app=str(data.get("app") or ""),
            pages={page_id: PageRecord.from_dict(item) for page_id, item in (data.get("pages") or {}).items()},
            edges=[Edge.from_dict(item) for item in data.get("edges") or []],
            root_page_id=data.get("root_page_id"),
            functions={fid: FunctionRecord.from_dict(item) for fid, item in (data.get("functions") or {}).items()},
            next_function_ordinal=int(data.get("next_function_ordinal") or 1),
            identity_overrides={key: bool(value) for key, value in (data.get("identity_overrides") or {}).items()},
            pending_page_descriptions=dict(data.get("pending_page_descriptions") or {}),
            coverage_reviewed=bool(data.get("coverage_reviewed", False)),
        )
