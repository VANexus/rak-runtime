"""
流式投机思考（Streaming Speculative Thinking）—— 里程碑 D

设计依据：StreamMA 思想（头部步骤质量高，完整结果一出现即可提前返回，
不等待 LLM stream 结束），系统化为可复用、可验证的投机执行层。

核心概念（呼应 DSH「内部校验回溯」的校验一环）：
- 流式累积：逐 chunk 追加 LLM 输出
- 投机解析：每次累积后尝试提取"完整可解析的中间结果"（StreamMA）
- 投机验证：解析出的动作必须落在可用动作集内才采信（避免提前返回非法动作）
- 提前返回：验证通过即结束流式，延迟从"完整响应"缩短到"合法结果出现"
- 投机统计：记录提前返回命中次数，用于评估投机价值

与现有 StreamMA 的关系：把分散在 decision_engine._llm_decide 的提前返回逻辑
抽象为独立、可单测的子系统，并补充"动作合法性验证 + 命中统计"两个环节。
"""

import json
import logging
from typing import Callable, List, Optional

logger = logging.getLogger(__name__)


def try_extract_json(text: str) -> Optional[dict]:
    """从（可能含 markdown 的）文本中投机提取完整 JSON。

    StreamMA 核心：一旦出现"看起来完整"的 JSON 段即尝试解析，
    而不等整个响应结束。无法解析返回 None（继续累积）。
    """
    if not text or "{" not in text:
        return None
    text = text.strip()
    # 剥离 markdown 代码块（```json ... ```）
    if text.startswith("```"):
        parts = text.split("```")
        if len(parts) >= 3:
            text = parts[1]
            if text.startswith("json"):
                text = text[4:]
        text = text.strip()
    if "}" not in text:
        return None
    try:
        start = text.find("{")
        end = text.rfind("}") + 1
        return json.loads(text[start:end])
    except (json.JSONDecodeError, ValueError):
        return None


def valid_action_result(parsed: dict, available_actions: List[str]) -> bool:
    """投机验证：解析出的动作必须合法（内部校验一环）。

    - 必须有 action 字段
    - action 必须在可用动作集内（否则提前返回会产出越界动作）
    """
    if not isinstance(parsed, dict):
        return False
    action = parsed.get("action")
    if not action:
        return False
    if available_actions and action not in available_actions:
        return False
    return True


class StreamingDecider:
    """流式投机决策器：逐 chunk 累积 LLM 输出，投机验证通过即提前返回。

    Args:
        stream_fn: 流式回调，入参 (accumulated_text) -> None，
            实现方在回调里推动真实 LLM stream 并向 self 追加 chunk。
        available_actions: 合法动作集（投机验证用）
        validate: 是否做动作合法性验证（默认开）
    """

    def __init__(self, available_actions: List[str], validate: bool = True):
        self.available_actions = list(available_actions)
        self.validate = validate
        self._accumulated = ""
        self._early_hits = 0        # 投机提前返回次数
        self._total = 0             # 总决策次数

    def feed(self, chunk: str) -> Optional[dict]:
        """追加一个流式 chunk，尝试投机解析/验证。命中返回结果，否则 None。

        调用方把每个 stream chunk 传入；一旦返回非 None 即应停止流式。
        """
        self._accumulated += chunk
        if "{" not in self._accumulated or "}" not in self._accumulated:
            return None
        parsed = try_extract_json(self._accumulated)
        if parsed is None:
            return None
        if self.validate and not valid_action_result(parsed, self.available_actions):
            return None  # 非法/不完整中间态，继续累积（后续可能补全）
        return parsed

    def early_hit(self) -> None:
        """标记一次投机提前返回成功（外部确认结果可用后调用）。"""
        self._early_hits += 1

    def begin(self) -> None:
        """开始一次决策（重置累积）。"""
        self._accumulated = ""
        self._total += 1

    @property
    def accumulated(self) -> str:
        return self._accumulated

    def stats(self) -> dict:
        """投机统计：提前返回命中率等。"""
        return {
            "early_hits": self._early_hits,
            "total_decisions": self._total,
            "hit_rate": f"{self._early_hits / max(self._total, 1):.1%}",
        }
