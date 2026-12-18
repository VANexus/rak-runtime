"""
双系统决策器（System 1 / System 2 Decider）—— 将现有决策快速路径接入双系统编排

设计依据：Kahneman 双系统（*Thinking, Fast and Slow* 2011），见 dual_process.py。

本模块把 DecisionEngine 已有的快速路径（CogRec 规则、ActionMemory 重放、反射弧）
包成 System 1 的 FastQualifier，把 agent 深思（_agent_decide）包成 System 2 的
SlowReasoner，交由 DualProcessOrchestrator 显式编排。

与 decide() 的关系：
- 本决策器**复用** DecisionEngine 实例方法，不复制已接线的决策逻辑（DRY）。
- 通过 env  RAK_DUAL_PROCESS=1 可选启用；未启用时 brain 仍走原 decide()，
  保证默认行为与既有 342 项测试不回归。

System 1 置信度语义（各快速路径的采信来源）：
- CogRec 规则命中的 confidence：来自规则的自学习置信（从成功次数累积）
- ActionMemory 重放 confidence：精确重放用字符相似度，LLM 重放用 LLM 评估
- 反射弧 confidence：_reflex_path 内部已要求 ≥0.85 才返回，故固定映射 0.85
（三者都"置信够才产出动作"，正是 System 1"启发式但不盲目"的体现）
"""

import os
from typing import List, Optional

from src.core.dual_process import (
    DualProcessOrchestrator, FastDecision, DecisionOutcome,
)


# env 开关：启用双系统决策路径（默认关，保持向后兼容）
DUAL_PROCESS_ENV = "RAK_DUAL_PROCESS"
# 反射弧内部已以置信 ≥0.85 才产出动作（见 decision_engine._reflex_path），
# 编排层将其映射为该值作为 System 1 采信依据。
REFLEX_CONFIDENCE = 0.85


class System1System2Decider:
    """用双系统编排器驱动 DecisionEngine 的快速路径 + 深思。"""

    def __init__(self, engine, fast_confidence_threshold: float = 0.5):
        """
        Args:
            engine: 已初始化的 DecisionEngine 实例（复用其方法，不复制逻辑）
            fast_confidence_threshold: System 1 采信门槛；调高更保守（更多深思）
        """
        self.engine = engine

        def _cogrec(query: str, actions: List[str]) -> Optional[FastDecision]:
            # 语义：engine 若提供 _get_cog_rec 方法（受控替身/未来重构版），
            # 直接用其返回值（None = 未配置/未命中，不 fallback）；
            # engine 无该方法（当前 DecisionEngine 的 _get_* 是模块级函数）才取全局单例。
            if hasattr(self.engine, "_get_cog_rec"):
                cog = self.engine._get_cog_rec()
            else:
                from src.core.decision_engine import _get_cog_rec
                cog = _get_cog_rec()
            if not cog:
                return None
            r = cog.match(query, actions)
            if not r or not r.get("action"):
                return None
            return FastDecision(
                action=r["action"], confidence=float(r.get("confidence", 0.5)),
                source="cogrec", params_json=r.get("params_json", "{}"))

        def _action_mem(query: str, actions: List[str]) -> Optional[FastDecision]:
            if hasattr(self.engine, "_get_action_memory"):
                am = self.engine._get_action_memory()
            else:
                from src.core.decision_engine import _get_action_memory
                am = _get_action_memory()
            if not am:
                return None
            r = am.replay(query, actions)
            if not r or not r.get("action"):
                return None
            return FastDecision(
                action=r["action"], confidence=float(r.get("confidence", 0.7)),
                source="action_memory", params_json=r.get("params_json", "{}"),
                meta={"answer": r.get("answer", "")})

        def _reflex(query: str, actions: List[str]) -> Optional[FastDecision]:
            # _reflex_path 是引擎实例方法，内部已过滤置信/可用动作
            r = engine._reflex_path(query, actions)
            if not r or not r.get("action"):
                return None
            return FastDecision(action=r["action"], confidence=REFLEX_CONFIDENCE,
                                source="reflex")

        def _system2(query: str, actions: List[str]) -> Optional[dict]:
            # 复用引擎的 agent 深思；用最小上下文（与 decide 一致的用户消息语义）
            system_prompt = engine._build_fallback_prompt(actions)
            user_msg = f"用户说: {query}"
            return engine._agent_decide(query, actions, system_prompt, user_msg,
                                        trace_id="dual-process")

        self._orchestrator = DualProcessOrchestrator(
            fast=[_cogrec, _action_mem, _reflex],
            slow=_system2,
            fast_confidence_threshold=fast_confidence_threshold,
        )

    def decide(self, query: str, available_actions: List[str]) -> DecisionOutcome:
        """执行双系统决策，返回编排结果。"""
        return self._orchestrator.decide(query, available_actions)


def dual_process_enabled() -> bool:
    """RAK_DUAL_PROCESS=1 时启用双系统决策路径。"""
    return os.getenv(DUAL_PROCESS_ENV, "0") == "1"
