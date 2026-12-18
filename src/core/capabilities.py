"""
能力描述加载器 —— 动作空间由硬件约束 + OTA 动态决定，不写死在 Python 模块级常量。

设计依据（设计文档 §4.2c / 原则 P3）：
受控动作空间（available_actions）本质是一块硬件的「能力清单」，而非代码常量：
- 硬件约束：不同设备（ESP32-C3 小车、机械臂、网关）能执行的动作不同；
- 可 OTA：能力清单随固件/配置空中升级动态变化，运行时读取而非编译期钉死。

加载优先级：
1. 显式传入 device/capabilities 路径（调用方注入，测试友好）
2. env RAK_CAPABILITIES 指向的能力文件（OTA 下发位置）
3. env RAK_PERSONA / 设备标识推断的 data/capabilities/<device>.json
4. 兜底:内置保险默认（离线/无配置时，与旧 DEFAULT_ACTIONS 一致，标注为保险默认）

能力文件格式（JSON）：
{
  "device": "rak-esp",
  "version": "3",
  "actions": ["shake_head", "wave_hand", "idle", ...],
  "description": "ESP32-C3 小车当前固件能力"
}
"""

import json
import logging
import os
from typing import List, Optional

logger = logging.getLogger(__name__)

# 保险默认：仅当无任何能力配置时兜底，非事实源（与旧 DEFAULT_ACTIONS 一致，保向后兼容）
FALLBACK_ACTIONS = [
    "shake_head", "wave_hand", "lock_open", "lock_close",
    "move_forward", "move_back", "turn_left", "turn_right",
    "dance", "nod", "light_on", "light_off",
    "emergency_stop", "idle",
]

# 能力文件默认目录（gitignored 的运行数据，可 OTA 覆盖）
_CAPABILITIES_DIR = os.path.join("data", "capabilities")


def _resolve_path(actions_env: Optional[str], device: Optional[str]) -> Optional[str]:
    """解析能力文件路径。返回 None 表示无可用配置。
    """
    # 1. 显式 env 指向（OTA 下发入口）
    if actions_env:
        if os.path.isabs(actions_env) or os.path.exists(actions_env):
            return actions_env
    # 2. 设备名推断
    if device:
        candidate = os.path.join(_CAPABILITIES_DIR, f"{device}.json")
        if os.path.exists(candidate):
            return candidate
    # 3. 目录下唯一能力文件
    if os.path.isdir(_CAPABILITIES_DIR):
        try:
            files = [f for f in os.listdir(_CAPABILITIES_DIR) if f.endswith(".json")]
            if len(files) == 1:
                return os.path.join(_CAPABILITIES_DIR, files[0])
        except OSError:
            pass
    return None


def load_capability(path: Optional[str], device: Optional[str],
                    env: Optional[str]) -> Optional[dict]:
    """从能力文件读取能力描述；文件缺失/损坏时返回 None（不抛异常，优雅降级）。
    """
    p = path or _resolve_path(env, device)
    if not p or not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        actions = data.get("actions") or data.get("available_actions")
        if not isinstance(actions, list) or not actions:
            logger.warning("[Capabilities] 能力文件 %s 无有效 actions，忽略", p)
            return None
        return data
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("[Capabilities] 读取能力文件 %s 失败: %s", p, e)
        return None


def load_actions(device: Optional[str] = None,
                 capabilities_path: Optional[str] = None,
                 fallback: Optional[List[str]] = None) -> List[str]:
    """加载受控动作空间。

    Args:
        device: 设备标识（如 'rak-esp'），用于推断 data/capabilities/<device>.json
        capabilities_path: 显式能力文件路径（优先级最高，测试注入友好）
        fallback: 无可用配置时的保险默认

    Returns:
        动作名列表（非空）。永不返回空列表——无配置时返回 fallback。
    """
    env = os.environ.get("RAK_CAPABILITIES") or os.environ.get("RAK_ACTIONS_FILE")
    cap = load_capability(capabilities_path, device, env)
    if cap is not None:
        logger.info("[Capabilities] 动作空间来自能力文件: %s → %d 动作",
                    capabilities_path or env or device, len(cap["actions"]))
        return list(cap["actions"])
    return list(fallback or FALLBACK_ACTIONS)
