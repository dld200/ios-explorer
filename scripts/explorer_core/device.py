"""Device 抽象：traversal 只依赖这个接口，单测用 FakeDevice 替换真机。

WdaDevice 负责把 Action 翻译成 WDA 原语：
- tap：优先 selector 定位（客户端内建滚动查找），无 selector 时退回 rect 中心点；
- input：定位 -> 点击聚焦 -> 清空 -> 输入 -> 回车；
- swipe：有 rect 在元素上滑（如左滑 cell 露出 Delete），无 rect 全屏滑（如下滑关 sheet）；
- drag：源元素中心按住后拖到目标元素中心（dragfromtoforduration，duration 是按住时长，
  拖拽排序类交互需要先长按激活）；
- edge_back_swipe：屏幕左边缘右滑的系统返回手势。
"""
from __future__ import annotations

from typing import Optional, Protocol, Tuple

from .models import Action, Snapshot
from .tree import parse_page
from .wda import Locator, WdaClient, WdaError


class Device(Protocol):
    def launch(self) -> None: ...
    def relaunch(self) -> None: ...
    def capture(self) -> Snapshot: ...
    def screenshot(self) -> bytes: ...
    def execute(self, action: Action) -> None: ...
    def window_size(self) -> Tuple[float, float]: ...
    def dismiss_alert(self) -> bool: ...
    def wait(self, seconds: float) -> None: ...


class WdaDevice:
    def __init__(self, client: WdaClient, bundle_id: str) -> None:
        self.client = client
        self.bundle_id = bundle_id

    def launch(self) -> None:
        if not self.client.session_alive():
            self.client.start_session(self.bundle_id)

    def relaunch(self) -> None:
        self.launch()
        self.client.relaunch_app(self.bundle_id)

    def capture(self) -> Snapshot:
        source_xml = self.client.source()
        controls, tree = parse_page(source_xml)
        return Snapshot(controls=controls, tree=tree, source_xml=source_xml)

    def screenshot(self) -> bytes:
        return self.client.screenshot()

    def window_size(self) -> Tuple[float, float]:
        return self.client.window_size()

    def dismiss_alert(self) -> bool:
        return self.client.dismiss_alert()

    def wait(self, seconds: float) -> None:
        self.client.wait(seconds)

    def execute(self, action: Action) -> None:
        handler = {
            "tap": self._tap,
            "input": self._input,
            "long_press": self._long_press,
            "swipe": self._swipe,
            "drag": self._drag,
            "edge_back_swipe": self._edge_back_swipe,
        }.get(action.action_type)
        if handler is None:
            raise WdaError("unsupported action type: %s" % action.action_type)
        handler(action)

    def _locator(self, action: Action) -> Optional[Locator]:
        return Locator.from_selector(action.selector) if action.selector else None

    def _tap(self, action: Action) -> None:
        locator = self._locator(action)
        if locator is not None:
            self.client.tap_locator(locator)
            return
        if not action.rect:
            raise WdaError("tap action missing selector and rect")
        self.client.tap(action.rect["x"] + action.rect["width"] / 2, action.rect["y"] + action.rect["height"] / 2)

    def _input(self, action: Action) -> None:
        locator = self._locator(action)
        if locator is not None:
            self.client.tap_locator(locator)
            self.client.clear_text(locator)
        elif action.rect:
            self.client.tap(action.rect["x"] + action.rect["width"] / 2, action.rect["y"] + action.rect["height"] / 2)
        self.client.input_text(action.text or "test")

    def _long_press(self, action: Action) -> None:
        rect = self._target_rect(action)
        center_x, center_y = rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2
        self.client.swipe(center_x, center_y, center_x, center_y, duration_seconds=0.8)

    def _swipe(self, action: Action) -> None:
        direction = action.direction or "left"
        if action.rect or action.selector:
            rect = self._target_rect(action)
        else:
            width, height = self.client.window_size()
            rect = {"x": width * 0.1, "y": height * 0.1, "width": width * 0.8, "height": height * 0.8}
        center_y = rect["y"] + rect["height"] / 2
        center_x = rect["x"] + rect["width"] / 2
        moves = {
            "left": (rect["x"] + rect["width"] * 0.85, center_y, rect["x"] + rect["width"] * 0.15, center_y),
            "right": (rect["x"] + rect["width"] * 0.15, center_y, rect["x"] + rect["width"] * 0.85, center_y),
            "up": (center_x, rect["y"] + rect["height"] * 0.85, center_x, rect["y"] + rect["height"] * 0.15),
            "down": (center_x, rect["y"] + rect["height"] * 0.15, center_x, rect["y"] + rect["height"] * 0.85),
        }
        self.client.swipe(*moves[direction], duration_seconds=0.2)

    def _drag(self, action: Action) -> None:
        source = self._target_rect(action)
        target = self._drag_target_rect(action)
        self.client.swipe(
            source["x"] + source["width"] / 2,
            source["y"] + source["height"] / 2,
            target["x"] + target["width"] / 2,
            target["y"] + target["height"] / 2,
            duration_seconds=1.0,
        )

    def _drag_target_rect(self, action: Action):
        if action.target_selector:
            try:
                return self.client.find_element_rect(Locator.from_selector(action.target_selector))
            except WdaError:
                if not action.target_rect:
                    raise
        if not action.target_rect:
            raise WdaError("drag action missing target_selector and target_rect")
        return action.target_rect

    def _edge_back_swipe(self, action: Action) -> None:
        width, height = self.client.window_size()
        self.client.swipe(width * 0.02, height * 0.5, width * 0.85, height * 0.5, duration_seconds=0.1)

    def _target_rect(self, action: Action):
        # 手势优先用 selector 实时定位（元素可能已随滚动移位），rect 只兜底
        locator = self._locator(action)
        if locator is not None:
            try:
                return self.client.find_element_rect(locator)
            except WdaError:
                if not action.rect:
                    raise
        if not action.rect:
            raise WdaError("%s action missing selector and rect" % action.action_type)
        return action.rect
