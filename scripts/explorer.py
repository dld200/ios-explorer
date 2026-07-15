#!/usr/bin/env python3
"""iOS 页面遍历 CLI。

Python 只采集屏幕、执行 AI 的单步动作并记账；页面身份和下一步动作完全来自 AI。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from explorer_core.device import WdaDevice  # noqa: E402
from explorer_core.wda import WdaClient, WdaError  # noqa: E402
from page_traversal.runner import PageTraversal  # noqa: E402
from page_traversal.store import TraversalStore  # noqa: E402

NEED_AI_EXIT_CODE = 20


def state_root() -> Path:
    """返回工作区外的状态根目录，允许调用方显式覆盖。"""
    configured = os.environ.get("IOS_EXPLORER_STATE_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(tempfile.gettempdir()) / "ios-explorer-state"


def run(session_id: str, bundle_id: str = None, wda_url: str = None, inspect: bool = False) -> int:
    store = TraversalStore(session_id, state_root())
    if store.state.get("protocol_version") != 6:
        return _emit({"status": "error", "message": "旧协议会话不兼容，请使用新的 session id"}, 1)
    if bundle_id:
        store.state["bundle_id"] = bundle_id
    if wda_url:
        store.state["wda_url"] = wda_url
    if not store.state.get("bundle_id") or not store.state.get("wda_url"):
        return _emit({"status": "error", "message": "首次运行需要 --bundle-id 和 --wda-url"}, 1)

    client = WdaClient(str(store.state["wda_url"]))
    client.session_id = store.state.get("wda_session_id")
    device = WdaDevice(client, str(store.state["bundle_id"]))
    try:
        if inspect:
            if not store.state.get("wda_session_id"):
                return _emit({"status": "error", "message": "--inspect 需要已有 WDA session，不会重新打开 App"}, 1)
            result = PageTraversal(device, store).inspect_once()
        else:
            device.launch()
            result = PageTraversal(device, store).run_once()
    except WdaError as exc:
        store.state["status"] = "error"
        store.state["last_error"] = str(exc)
        store.save()
        return _emit({"status": "error", "message": "WDA 交互失败: %s" % exc}, 1)

    store.state["wda_session_id"] = client.session_id
    store.save()
    return _emit(result, NEED_AI_EXIT_CODE if result["status"] == "need_ai_input" else 0)


def _emit(payload, exit_code: int) -> int:
    print(json.dumps(payload, ensure_ascii=False))
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description="AI 驱动的 iOS 页面遍历")
    sub = parser.add_subparsers(dest="cmd", required=True)
    command = sub.add_parser("run", help="启动或继续页面遍历")
    command.add_argument("--session", required=True)
    command.add_argument("--bundle-id")
    command.add_argument("--wda-url")
    command.add_argument("--inspect", action="store_true", help="只识别当前页面，不打开 App 或执行动作")
    args = parser.parse_args()
    return run(args.session, args.bundle_id, args.wda_url, args.inspect)


if __name__ == "__main__":
    sys.exit(main())
