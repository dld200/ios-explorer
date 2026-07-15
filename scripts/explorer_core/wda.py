"""WebDriverAgent HTTP 客户端（纯标准库 urllib，零第三方依赖）。

移植自 v2 的 HttpWdaClient，删掉了 press_back / _tap_back_candidate 等
与遍历策略重叠的逻辑——返回手势是 traversal/device 层的事，客户端只提供原语。

保留的关键行为：
- find_element 内建"滚动查找 + 确保可见"的自愈（元素在屏幕外时自动滚动）；
- urlopen 超时不总是包装成 URLError，必须同时 except OSError，否则超时直接崩进程；
- 错误响应里的 traceback 字段（一大坨堆栈地址）从日志里剔除。

日志约定：客户端不记 HTTP 请求/响应明细，只在出错时记 error；
操作流水由 traversal 层的中文日志和 action_log.jsonl 负责。
"""
from __future__ import annotations

import base64
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .png_resize import shrink_png

logger = logging.getLogger(__name__)

SESSION_SETTINGS = {
    "ignoreUnimportantViews": True,
    "simpleIsVisibleCheck": True,
    "snapshotMaxDepth": 40,
    "waitForIdleTimeout": 0,
}


class WdaError(RuntimeError):
    """WDA 交互失败的基类。"""


class WdaConnectionError(WdaError):
    """WDA 连不上/超时。"""


class WdaCommandError(WdaError):
    """WDA 拒绝或执行失败。"""


class WdaElementNotFoundError(WdaError):
    """selector 定位不到元素。"""


@dataclass(frozen=True)
class Locator:
    using: str  # accessibility_id | predicate
    value: str

    @classmethod
    def from_selector(cls, selector: Dict[str, str]) -> "Locator":
        if "accessibility_id" in selector:
            return cls("accessibility_id", selector["accessibility_id"])
        if "predicate" in selector:
            return cls("predicate", selector["predicate"])
        using, value = next(iter(selector.items()))
        return cls(using, value)

    @property
    def strategy(self) -> str:
        return {"accessibility_id": "accessibility id", "predicate": "predicate string"}.get(self.using, self.using)


class WdaClient:
    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 50.0,
        max_scroll_attempts: int = 1,
        scroll_pause_seconds: float = 0.25,
        screenshot_max_dimension: int = 500,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_scroll_attempts = max_scroll_attempts
        self.scroll_pause_seconds = scroll_pause_seconds
        self.screenshot_max_dimension = screenshot_max_dimension
        self.session_id: Optional[str] = None

    # -- 会话 ---------------------------------------------------------------

    def healthcheck(self) -> None:
        self._request("GET", "/status")

    def start_session(self, bundle_id: str, launch_args: Optional[List[str]] = None) -> str:
        capabilities = {"bundleId": bundle_id, "arguments": launch_args or [], "shouldWaitForQuiescence": False}
        data = self._request(
            "POST",
            "/session",
            {"capabilities": {"alwaysMatch": capabilities}, "desiredCapabilities": capabilities},
        )
        value = data.get("value", data)
        session_id = data.get("sessionId") or (value.get("sessionId") if isinstance(value, dict) else None)
        if not session_id:
            raise WdaCommandError("WDA did not return a session id.")
        self.session_id = str(session_id)
        self.update_settings(SESSION_SETTINGS)
        logger.info("WDA session started bundle_id=%s session_id=%s", bundle_id, self.session_id)
        return self.session_id

    def update_settings(self, settings: Dict[str, Any]) -> None:
        self._session_request("POST", "/appium/settings", {"settings": dict(settings)})

    def session_alive(self) -> bool:
        if not self.session_id:
            return False
        try:
            self._session_request("GET", "/window/rect")
            return True
        except WdaError:
            return False

    def relaunch_app(self, bundle_id: str) -> None:
        """强制重启目标 App，回到已知初始状态（根页面），供路径重放导航使用。"""
        logger.info("WDA relaunch app bundle_id=%s", bundle_id)
        self._session_request("POST", "/wda/apps/terminate", {"bundleId": bundle_id})
        self._session_request("POST", "/wda/apps/launch", {"bundleId": bundle_id})

    # -- 读取 ---------------------------------------------------------------

    def source(self) -> str:
        value = self._session_request("GET", "/source?scope=visible").get("value")
        if isinstance(value, str):
            return value
        raise WdaCommandError("WDA source response did not contain XML text.")

    def screenshot(self) -> bytes:
        value = self._session_request("GET", "/screenshot").get("value")
        if not isinstance(value, str):
            raise WdaCommandError("WDA screenshot response did not contain base64 data.")
        return shrink_png(base64.b64decode(value), max_dimension=self.screenshot_max_dimension)

    def window_size(self) -> Tuple[float, float]:
        for path in ("/window/size", "/window/rect"):
            try:
                value = self._session_request("GET", path).get("value") or {}
                return float(value["width"]), float(value["height"])
            except (KeyError, TypeError, ValueError, WdaError):
                continue
        raise WdaCommandError("WDA window size unavailable.")

    # -- 动作原语 -----------------------------------------------------------

    def tap(self, x: float, y: float) -> None:
        self._session_request("POST", "/wda/tap", {"x": x, "y": y})

    def tap_locator(self, locator: Locator) -> None:
        rect = self.find_element_rect(locator)
        width, height = self.window_size()
        center_x = min(max(rect["x"] + rect["width"] / 2, 1), max(width - 1, 1))
        center_y = min(max(rect["y"] + rect["height"] / 2, 1), max(height - 1, 1))
        self.tap(center_x, center_y)

    def input_text(self, text: str) -> None:
        self._session_request("POST", "/wda/keys", {"value": [text]})

    def press_return(self) -> None:
        self._session_request("POST", "/wda/keys", {"value": ["\r"]})

    def clear_text(self, locator: Locator) -> None:
        element_id = self._find_element_once(locator)
        if element_id:
            self._session_request("POST", "/element/%s/clear" % element_id, {})

    def swipe(self, start_x: float, start_y: float, end_x: float, end_y: float, duration_seconds: float = 0.2) -> None:
        self._session_request(
            "POST",
            "/wda/dragfromtoforduration",
            {"fromX": start_x, "fromY": start_y, "toX": end_x, "toY": end_y, "duration": duration_seconds},
        )

    def wait(self, seconds: float) -> None:
        time.sleep(seconds)

    # -- 系统弹窗 -----------------------------------------------------------

    def alert_text(self) -> Optional[str]:
        try:
            value = self._session_request("GET", "/alert/text").get("value")
            return value if isinstance(value, str) else None
        except WdaError:
            return None

    def dismiss_alert(self, accept: bool = True) -> bool:
        """关闭系统权限弹窗之类的 alert。优先 accept（授权），失败再 dismiss。"""
        endpoints = ["/alert/accept", "/alert/dismiss"] if accept else ["/alert/dismiss", "/alert/accept"]
        for endpoint in endpoints:
            try:
                self._session_request("POST", endpoint, {})
                return True
            except WdaError:
                continue
        return False

    # -- 元素查找（内建滚动自愈） ---------------------------------------------

    def find_element_rect(self, locator: Locator) -> Dict[str, float]:
        _, height = self.window_size()
        last_signature: Optional[tuple] = None
        for attempt in range(self.max_scroll_attempts + 1):
            element_id = self._find_element_once(locator)
            if element_id is None:
                if attempt >= self.max_scroll_attempts:
                    break
                self._scroll_screen("up")
                self.wait(self.scroll_pause_seconds)
                continue

            rect = self._element_rect(element_id)
            if rect and self._visible(element_id) and 0 <= rect["y"] + rect["height"] / 2 <= height:
                return rect
            if attempt >= self.max_scroll_attempts:
                break
            signature = tuple(round(rect[key]) for key in ("x", "y", "width", "height")) if rect else None
            if signature is not None and signature == last_signature:
                break  # 滚不动了，元素位置不再变化
            last_signature = signature
            direction = "down" if rect and rect["y"] + rect["height"] <= 0 else "up"
            self._scroll_screen(direction)
            self.wait(self.scroll_pause_seconds)
        raise WdaElementNotFoundError("Element not found or not visible after scrolling: %s=%s" % (locator.using, locator.value))

    def _find_element_once(self, locator: Locator) -> Optional[str]:
        try:
            data = self._session_request("POST", "/element", {"using": locator.strategy, "value": locator.value})
        except WdaCommandError:
            return None
        value = data.get("value")
        if not isinstance(value, dict):
            return None
        element_id = value.get("ELEMENT") or value.get("element-6066-11e4-a52e-4f735466cecf")
        return str(element_id) if element_id else None

    def _element_rect(self, element_id: str) -> Optional[Dict[str, float]]:
        try:
            value = self._session_request("GET", "/element/%s/rect" % element_id).get("value") or {}
            return {key: float(value[key]) for key in ("x", "y", "width", "height")}
        except (KeyError, TypeError, ValueError, WdaError):
            return None

    def _visible(self, element_id: str) -> bool:
        try:
            value = self._session_request("GET", "/element/%s/attribute/visible" % element_id).get("value")
        except WdaError:
            return False
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes"}

    def _scroll_screen(self, direction: str) -> None:
        width, height = self.window_size()
        x = width * 0.5
        if direction == "down":
            self.swipe(x, height * 0.28, x, height * 0.76, 0.2)
        else:
            self.swipe(x, height * 0.76, x, height * 0.28, 0.2)

    # -- HTTP ---------------------------------------------------------------

    def _session_request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self.session_id is None:
            raise WdaCommandError("WDA session has not been started.")
        return self._request(method, "/session/%s%s" % (self.session_id, path), payload)

    def _request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from urllib import error, request

        url = self.base_url + path
        started = time.monotonic()
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        req = request.Request(url, data=body, method=method, headers={"Content-Type": "application/json"})
        try:
            with request.urlopen(req, timeout=self.timeout_seconds) as response:
                text = response.read().decode("utf-8")
        except error.HTTPError as exc:
            text = exc.read().decode("utf-8", errors="replace")
            message = _error_message(text, exc)
            logger.error("WDA !! %s %s status=%s duration_ms=%d error=%s", method, path, exc.code, _elapsed_ms(started), message)
            raise WdaCommandError("WDA command failed: %s" % message) from exc
        except (error.URLError, OSError) as exc:
            logger.error("WDA !! %s %s duration_ms=%d connection_error=%s", method, path, _elapsed_ms(started), exc)
            raise WdaConnectionError("WDA request failed: %s %s: %s" % (method, url, exc)) from exc

        if not text:
            return {}
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise WdaCommandError("WDA returned non-JSON response for %s %s" % (method, url)) from exc
        value = data.get("value")
        if isinstance(value, dict) and value.get("error"):
            logger.error("WDA !! %s %s command_error=%s", method, path, value.get("message") or value.get("error"))
            raise WdaCommandError("WDA command failed: %s" % (value.get("message") or value.get("error")))
        return data


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _error_message(text: str, exc: Exception) -> str:
    try:
        value = json.loads(text).get("value")
    except (json.JSONDecodeError, AttributeError):
        return text[:300] or str(exc)
    if isinstance(value, dict):
        return str(value.get("message") or value.get("error") or text[:300])
    return text[:300]
