"""WDA source XML 的解析与清洗：原始树 -> Control 列表。

清洗分两步（移植自 v2，规则里的注释是真实踩坑结论）：
1. prune：递归删掉键盘/静态文本/无名装饰叶子，收起空壳单子包装层；
2. 提取：可交互类型 + 有文字的导航栏保留为 Control，并生成稳定 selector。

selector 生成原则：
- 绝不使用坐标和 xpath 做主定位；
- 运行时才产生的实例标识（URI scheme 或裸 UUID）不能当 selector；
- 文案里带数字/日期的（如 "Today, 3 reminders"）改用稳定前缀 BEGINSWITH 匹配。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .models import Control, Rect


class TreeParseError(ValueError):
    """WDA source XML 无法解析。"""


ACTIONABLE_TYPES = {
    "XCUIElementTypeButton",
    "XCUIElementTypeCell",
    "XCUIElementTypeLink",
    "XCUIElementTypeTabBar",
    "XCUIElementTypeTextField",
    "XCUIElementTypeSecureTextField",
    "XCUIElementTypeTextView",
    "XCUIElementTypeSearchField",
    "XCUIElementTypeSwitch",
    "XCUIElementTypeSlider",
    "XCUIElementTypeStepper",
    "XCUIElementTypeSegmentedControl",
    "XCUIElementTypePickerWheel",
}

INPUT_TYPES = {
    "XCUIElementTypeTextField",
    "XCUIElementTypeSecureTextField",
    "XCUIElementTypeTextView",
    "XCUIElementTypeSearchField",
}

KEYBOARD_TYPES = {"XCUIElementTypeKeyboard"}

TEXT_TYPES = {"XCUIElementTypeNavigationBar"}

# 有子节点也不能连子树一起删的结构容器
STRUCTURAL_TYPES = {
    "XCUIElementTypeWindow",
    "XCUIElementTypeNavigationBar",
    "XCUIElementTypeTabBar",
    "XCUIElementTypeCell",
    "XCUIElementTypeSplitView",
    "XCUIElementTypePageIndicator",
}

ROLE_BY_TYPE = {
    "XCUIElementTypeButton": "button",
    "XCUIElementTypeCell": "cell",
    "XCUIElementTypeLink": "link",
    "XCUIElementTypeTabBar": "tab_bar",
    "XCUIElementTypeTextField": "text_field",
    "XCUIElementTypeSecureTextField": "secure_text_field",
    "XCUIElementTypeTextView": "text_view",
    "XCUIElementTypeSearchField": "search_field",
    "XCUIElementTypeSwitch": "switch",
    "XCUIElementTypeSlider": "slider",
    "XCUIElementTypeStepper": "stepper",
    "XCUIElementTypeSegmentedControl": "segmented_control",
    "XCUIElementTypePickerWheel": "picker_wheel",
    "XCUIElementTypeNavigationBar": "navigation_bar",
}

INPUT_ROLES = {"text_field", "secure_text_field", "text_view", "search_field"}
TAP_ROLES = {"button", "cell", "link", "tab_bar", "switch", "segmented_control"}

_SPACE_RE = re.compile(r"\s+")
_URI_SCHEME_RE = re.compile(r"^<?[a-zA-Z][a-zA-Z0-9+.-]*://")
_UUID_RE = re.compile(
    r"^\{?(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32})\}?$",
    re.IGNORECASE,
)
_DIGIT_RUN_RE = re.compile(r"\d+")


@dataclass
class _Node:
    type: str
    name: str = ""
    label: str = ""
    value: str = ""
    placeholder: str = ""
    traits: str = ""
    enabled: bool = True
    visible: bool = True
    accessible: bool = False
    selected: bool = False
    rect: Rect = field(default_factory=lambda: Rect(0.0, 0.0, 0.0, 0.0))
    children: List["_Node"] = field(default_factory=list)

    @property
    def display_text(self) -> str:
        for value in (self.name, self.label, self.value, self.placeholder):
            if value:
                return _SPACE_RE.sub(" ", value.strip())
        return ""


def parse_source(source_xml: str) -> _Node:
    clean = source_xml.strip().lstrip("﻿")
    if not clean.startswith("<"):
        raise TreeParseError("Invalid WDA XML source: %s" % clean[:120])
    try:
        root = ET.fromstring(clean)
    except ET.ParseError as exc:
        raise TreeParseError("Invalid WDA XML source: %s" % exc) from exc
    return _build(root)


def parse_page(source_xml: str) -> Tuple[List[Control], Dict[str, object]]:
    """解析 + 清洗，返回（控件列表, 元素树）。

    元素树是给 AI 看的层级视图：只保留控件节点（非控件容器收起、子孙上提），
    节点带 tag/text/enabled/selected 和内部 key（traversal 会把 key 换成短 ID）。
    """
    root = parse_source(source_xml)
    _prune(root)
    controls: List[Control] = []
    children = _node_views(root, controls)
    return controls, {"tag": "Page", "children": children}


def extract_controls(source_xml: str) -> List[Control]:
    return parse_page(source_xml)[0]


def tree_from_controls(controls: List[Control]) -> Dict[str, object]:
    """没有原始树时（如测试的 FakeDevice）从控件列表合成一棵扁平树。"""
    return {"tag": "Page", "children": [view for view in (_control_view(c) for c in controls) if view]}


def _node_views(element: _Node, controls: List[Control]) -> List[Dict[str, object]]:
    control = _control_from(element)
    if control is not None:
        controls.append(control)
    child_views: List[Dict[str, object]] = []
    for child in element.children:
        child_views.extend(_node_views(child, controls))
    if control is None:
        return child_views  # 非控件容器：收起自己，子孙上提
    view = _control_view(control) or {}
    if child_views:
        view["children"] = child_views
    return [view]


def _control_view(control: Control) -> Dict[str, object]:
    view: Dict[str, object] = {"tag": control.raw_type.replace("XCUIElementType", "") or control.role}
    if control.text:
        view["text"] = control.text
    if not control.enabled:
        view["enabled"] = False
    if control.selected:
        view["selected"] = True
    key = control.key()
    if key:
        view["key"] = key
    return view


def _build(node: ET.Element) -> _Node:
    element = _Node(
        type=_attr(node, "type") or node.tag,
        name=_attr(node, "name") or "",
        label=_attr(node, "label") or "",
        value=_attr(node, "value") or "",
        placeholder=_attr(node, "placeholderValue") or _attr(node, "placeholder") or "",
        traits=_attr(node, "traits") or "",
        enabled=_bool_attr(node, "enabled", default=True),
        visible=_bool_attr(node, "visible", default=True),
        accessible=_bool_attr(node, "accessible", default=False),
        selected=_bool_attr(node, "selected", default=False),
        rect=Rect(
            x=_float_attr(node, "x"),
            y=_float_attr(node, "y"),
            width=_float_attr(node, "width"),
            height=_float_attr(node, "height"),
        ),
        children=[_build(child) for child in list(node)],
    )
    # 输入框没有 name 时用占位文案顶上，避免丢失语义
    if element.type in INPUT_TYPES and not element.name and element.placeholder:
        element.name = element.placeholder
    return element


def _prune(element: _Node) -> None:
    for child in list(element.children):
        _prune(child)

    new_children: List[_Node] = []
    for child in element.children:
        if _should_collapse(child):
            # 空壳单子包装层：用子节点替换自己，不丢内容
            new_children.extend(child.children)
        elif not _should_eliminate(child):
            new_children.append(child)
    element.children[:] = new_children


def _should_collapse(element: _Node) -> bool:
    if len(element.children) != 1:
        return False
    if not element.name.strip():
        return True
    # 与唯一子节点 bounds 基本一致的冗余层，即使有名字也和子节点重复
    child = element.children[0]
    return (
        element.rect.x == child.rect.x
        and element.rect.y == child.rect.y
        and abs(element.rect.width - child.rect.width) < 5
        and abs(element.rect.height - child.rect.height) < 5
    )


def _should_eliminate(element: _Node) -> bool:
    if element.type in INPUT_TYPES:
        return False
    if element.type in KEYBOARD_TYPES or _is_keyboard_key(element):
        return True
    # 静态文本不参与交互，判页签名也不依赖它（文案由控件自身携带）
    if element.type == "XCUIElementTypeStaticText":
        return True

    # 以下规则只对叶子生效：有子节点的容器即使自身无名，也可能包着有价值的子控件
    if element.children or element.type in STRUCTURAL_TYPES:
        return False
    if not element.accessible and element.type not in ACTIONABLE_TYPES:
        return True
    if len(element.name.strip()) < 3 and len(element.label.strip()) < 3:
        return True
    return False


def _is_keyboard_key(element: _Node) -> bool:
    traits = {part.strip() for part in element.traits.split(",") if part.strip()}
    return "KeyboardKey" in traits


def _control_from(element: _Node) -> Optional[Control]:
    if not element.visible or element.rect.area() <= 0:
        return None
    # 部分 iOS 列表把数据对象 UUID 直接暴露为 Cell 的 accessibility name。
    # 这种 cell 没有稳定业务身份，不生成控件；其可交互子节点仍会被 _node_views 上提保留。
    if element.type == "XCUIElementTypeCell" and _is_opaque_dynamic_id(element.display_text):
        return None
    accessible_other = (
        element.type == "XCUIElementTypeOther" and element.accessible and bool(element.display_text)
    )
    keep = element.type in ACTIONABLE_TYPES or accessible_other or (element.type in TEXT_TYPES and element.display_text)
    if not keep:
        return None
    # SwiftUI/系统组件有时把颜色圆点等可点击项暴露为 accessible Other；按按钮交给 AI。
    role = "button" if accessible_other else (ROLE_BY_TYPE.get(element.type) or element.type.replace("XCUIElementType", "").casefold())
    return Control(
        role=role,
        text=element.display_text,
        rect=element.rect,
        selector=_selector_for(element),
        enabled=element.enabled,
        visible=element.visible,
        selected=element.selected,
        raw_type=element.type,
    )


def _selector_for(element: _Node) -> Optional[Dict[str, str]]:
    for attr, text in (("name", element.name), ("label", element.label), ("value", element.value)):
        text = (text or "").strip()
        if not text or _is_opaque_dynamic_id(text):
            continue
        prefix = _dynamic_prefix(text)
        if prefix:
            return {"predicate": "type == '%s' AND %s BEGINSWITH '%s'" % (element.type, attr, _escape(prefix))}
        if attr == "name" and element.accessible:
            return {"accessibility_id": text}
        return {"predicate": "type == '%s' AND %s == '%s'" % (element.type, attr, _escape(text))}
    return None


def _is_opaque_dynamic_id(text: str) -> bool:
    """运行时才生成、不可复现的 URI 对象标识或裸 UUID。"""
    clean = text.strip()
    return bool(_URI_SCHEME_RE.match(clean) or _UUID_RE.fullmatch(clean))


def _dynamic_prefix(text: str) -> Optional[str]:
    """文案里带数字（数量/日期）时返回数字前的稳定前缀，供 BEGINSWITH 通配；文案稳定则返回 None。"""
    match = _DIGIT_RUN_RE.search(text)
    if not match:
        return None
    prefix = text[: match.start()].rstrip(" ,")
    return prefix if len(prefix) >= 3 else None


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _attr(node: ET.Element, name: str) -> Optional[str]:
    value = node.attrib.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _float_attr(node: ET.Element, name: str) -> float:
    value = _attr(node, name)
    try:
        return float(value) if value is not None else 0.0
    except ValueError:
        return 0.0


def _bool_attr(node: ET.Element, name: str, *, default: bool) -> bool:
    value = _attr(node, name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes"}
