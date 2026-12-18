"""
双系统决策编排器（Dual-Process Decision Orchestrator）—— System 1 / System 2 分层

理论依据：Kahneman, *Thinking, Fast and Slow* (2011)；Stanovich & West (2000)
双系统模型在决策中的经典分层（设计文档 §4.2a）：

- **System 1（快、直觉、启发式）**：一组并行的快速决策器，各自对确定性/高频
  情形给出动作并带置信度。运行成本低、延迟低。每个快速决策器必须给出显式
  置信门槛（confidence + threshold），置信不足则不采信、继续探测下一个。

- **System 2（慢、深思、分析）**：一个深思决策器，处理 System 1 无法确定的
  复杂/歧义情形。运行成本高、延迟高，但更稳健（可接入 LLM/agent 内核）。

- **仲裁（Arbitration）**：按序探测 System 1 决策器，直到有一个置信 ≥ 门槛；
  若全部不足则委托 System 2。这是"快速路径优先、深思兜底"的显式编排。

值域约定（防魔法数字）：
- confidence ∈ [0, 1]，threshold ∈ (0, 1]
- 快速决策器不得修改全局状态副作用（纯探测），由编排器决定是否采信
- 若快速决策器返回 None（无结果）视为置信 0

本模块是纯编排逻辑，不绑定任何具体决策实现（缓存/CogRec/反射弧/LLM 均可
实现 Qualifier 接口接入），因此可独立测试、零回归地演进。
"""

from dataclasses import dataclass, field
from typing import Callable, List, Optional


@dataclass
class FastDecision:
    """System 1 快速决策器的产出。"""
    action: str
    confidence: float            # [0, 1]
    source: str                  # 决策器来源标识（如 'rule'、'reflex'）
    params_json: str = "{}"
    meta: dict = field(default_factory=dict)


# System 1 决策器契约：输入查询/动作集，输出 FastDecision 或 None（未命中/置信 0）
FastQualifier = Callable[[str, List[str]], Optional[FastDecision]]

# System 2 决策器契约：输入查询/动作集，输出 dict（动作结果）或 None
# （现有 decision_engine._agent_decide 等深思入口天然满足此签名）
SlowReasoner = Callable[[str, List[str]], Optional[dict]]


class SystemTwoOutput(dict):
    """System 2 产出（兼容 dict 语义，便于与现有决策结果结构衔接）。"""
    pass


@dataclass
class DecisionOutcome:
    """一次决策编排的最终产出。"""
    action: str = ""
    confidence: float = 0.0
    source: str = ""            # 'system1:<source>' 或 'system2'
    system1_hits: List[str] = field(default_factory=list)  # 尝试过的 System 1 来源
    data: dict = field(default_factory=dict)               # 决策结果（dict 或 System 2 原样）
    status: str = "ok"

    def as_dict(self) -> dict:
        """转成决策结果 dict（与现有 {status,action,...} 结构衔接）。"""
        base = dict(self.data) if isinstance(self.data, dict) else {}
        base.setdefault("status", self.status)
        base.setdefault("action", self.action or base.get("action", ""))
        base.setdefault("_decision_source", self.source)
        return base


class DualProcessOrchestrator:
    """System 1 / System 2 决策编排器。

    Usage:
        orch = DualProcessOrchestrator(
            fast=[rule_qualifier, reflex_qualifier],
            slow=llm_reasoner,
            fast_confidence_threshold=0.5,
        )
        out = orch.decide("开门", ["lock_open", "idle"])
    """

    def __init__(self,
                 fast: List[FastQualifier],
                 slow: SlowReasoner,
                 fast_confidence_threshold: float = 0.5):
        """
        Args:
            fast: System 1 快速决策器列表，按序探测
            slow: System 2 深思决策器
            fast_confidence_threshold: System 1 采信的最低置信度 (0, 1]。
                默认 0.5（中等置信即采信）；调高则更保守（更多委托 System 2）。
        """
        self.fast = list(fast)
        self.slow = slow
        if not 0 < fast_confidence_threshold <= 1:
            raise ValueError("fast_confidence_threshold 必须在 (0, 1]")
        self.fast_confidence_threshold = fast_confidence_threshold

    def decide(self, query: str, available_actions: List[str]) -> DecisionOutcome:
        """执行一次双系统决策。

        1. 按序探测 System 1 快速决策器；第一个置信 ≥ 门槛者采信返回。
        2. 全部不足 → 委托 System 2 深思。
        """
        # ── System 1：快速探测 ──
        for qualifier in self.fast:
            result = qualifier(query, available_actions)
            if result is None:
                continue  # 未命中，探测下一个
            if result.confidence >= self.fast_confidence_threshold:
                return DecisionOutcome(
                    action=result.action,
                    confidence=result.confidence,
                    source=f"system1:{result.source}",
                    system1_hits=[result.source],
                    data={
                        "action": result.action,
                        "params_json": result.params_json,
                        "confidence": result.confidence,
                        "source": result.source,
                        **result.meta,
                    },
                )

        # ── System 2：深思兜底 ──
        slow_result = self.slow(query, available_actions) if self.slow else None
        if slow_result and slow_result.get("action"):
            return DecisionOutcome(
                action=slow_result["action"],
                confidence=float(slow_result.get("confidence", 0.7)),
                source="system2",
                data=dict(slow_result),
            )
        # System 2 也失败：无结果
        return DecisionOutcome(status="no_decision")
