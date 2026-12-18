"""
统一大脑入口（Brain Facade）— harness 的核心抽象。

CLI / A2A / benchmark / harness 各组件此前各自构建 SimpleNamespace 请求 +
DecisionEngine().decide()（三处重复）。这里收拢为单一入口：

    run_brain(text, trace_id, source) -> dict

所有文本 → 决策的调用统一走此函数；trace_id/source 用于区分调用方。
available_actions 可显式覆盖；未提供时由硬件能力描述（data/capabilities/*.json，
可 OTA）动态决定，而非写死的 Python 常量（设计原则 P3）。
DEFAULT_ACTIONS 仅为离线/无配置时的保险默认，且保留导出供 benchmark 等向后兼容。
"""

import os
from typing import Optional

# 保险默认（离线/无配置兜底，非事实源）。保留导出：src/harness/benchmark.py
# 仍 `from src.harness.brain import DEFAULT_ACTIONS` 构建其 AVAILABLE_ACTIONS。
DEFAULT_ACTIONS = [
    "shake_head", "wave_hand", "lock_open", "lock_close",
    "move_forward", "move_back", "turn_left", "turn_right",
    "dance", "nod", "light_on", "light_off",
    "emergency_stop", "idle",
]


def resolve_actions(device: Optional[str] = None,
                    available_actions: Optional[list] = None,
                    capabilities_path: Optional[str] = None) -> list:
    """解析受控动作空间：显式覆盖 > 硬件能力文件 > 保险默认。

    这是"动作空间由硬件约束 + OTA 决定"的落点——默认不再退回硬编码常量。
    """
    if available_actions:
        return list(available_actions)
    from src.core.capabilities import load_actions
    return list(load_actions(device=device, capabilities_path=capabilities_path,
                             fallback=DEFAULT_ACTIONS))


def run_brain(text: str, trace_id: str = "harness", source: str = "harness",
              available_actions: Optional[list] = None,
              device: Optional[str] = None,
              capabilities_path: Optional[str] = None) -> dict:
    """统一大脑入口：用户文本 → 决策 dict（走完整 DecisionEngine 链路）。

    device: 设备标识，用于加载该硬件的受控动作空间（可 OTA 更新）。
    capabilities_path: 显式能力文件路径，优先级最高（测试/特殊设备注入）。
    """
    from types import SimpleNamespace
    from src.core.decision_engine import DecisionEngine

    actions = resolve_actions(device, available_actions, capabilities_path)
    req = SimpleNamespace(
        version="v0",
        trace_id=trace_id or f"harness-{abs(hash(text)) % 10**6}",
        source=source,
        target="runtime:default",
        action="",
        state=text,
        available_actions=actions,
        params_json="{}",
    )
    # 双系统决策路径（Kahneman System1/2）：RAK_DUAL_PROCESS=1 可选启用。
    # 默认关 → 走原 decide()（保持 342 测试兼容）。
    from src.core.system12 import dual_process_enabled
    if dual_process_enabled():
        from src.core.system12 import System1System2Decider
        decider = System1System2Decider(DecisionEngine())
        outcome = decider.decide(text, actions)
        result = outcome.as_dict()
        result.setdefault("status", "ok")
        return result
    return DecisionEngine().decide(req)


def run_brain_single_shot(text: str, trace_id: str = "harness-single",
                          source: str = "harness",
                          available_actions: Optional[list] = None,
                          device: Optional[str] = None,
                          capabilities_path: Optional[str] = None) -> dict:
    """
    基线路径：强制 RAK_AGENT=0（单发 JSON 深思），走完 decide 后恢复环境。
    用于与 Agent 内核路径（LangGraph 工具循环）做 A/B 对比。
    """
    saved = os.environ.get("RAK_AGENT")
    os.environ["RAK_AGENT"] = "0"
    try:
        return run_brain(text, trace_id=trace_id, source=source,
                         available_actions=available_actions,
                         device=device, capabilities_path=capabilities_path)
    finally:
        if saved is None:
            os.environ.pop("RAK_AGENT", None)
        else:
            os.environ["RAK_AGENT"] = saved
