"""双系统决策编排器测试 —— System 1 / System 2 分层与仲裁

验证 Kahneman 双系统分层在代码里的编排语义：
- System 1 高置信命中 → 直接返回，不触达 System 2
- System 1 置信不足 / 未命中 → fall 到 System 2
- 按序探测：第一个够格者采信，后续决策器不调用
- System 2 兜底；System 2 也失败 → no_decision
- 阈值校验：非法阈值拒绝
"""

import pytest

from src.core.dual_process import (
    DualProcessOrchestrator, FastDecision, DecisionOutcome,
)


def _qd(action, conf, source="rule"):
    """构造一个返回固定 FastDecision 的 Qualifier。"""
    def q(query, actions):
        return FastDecision(action=action, confidence=conf, source=source)
    return q


def _none_q(query, actions):
    return None


def _slow(action="idle", conf=0.7):
    def s(query, actions):
        return {"status": "ok", "action": action, "confidence": conf, "answer": "好"}
    return s


class TestSystem1FastPath:
    def test_high_confidence_hit_skips_system2(self):
        """System 1 高置信命中 → 直接返回，System 2 不被调用"""
        slow_called = []
        slow = _slow("deep_think")
        def s(query, actions):
            slow_called.append(1)
            return slow(query, actions)
        orch = DualProcessOrchestrator(fast=[_qd("wave_hand", 0.95)], slow=s)
        out = orch.decide("挥手", ["wave_hand"])
        assert out.action == "wave_hand"
        assert out.source == "system1:rule"
        assert slow_called == []  # System 2 未被触达

    def test_confidence_below_threshold_falls_through(self):
        """System 1 置信 < 门槛 → 不采信，fall 到 System 2"""
        orch = DualProcessOrchestrator(
            fast=[_qd("wave_hand", 0.3)], slow=_slow("idle"), fast_confidence_threshold=0.5)
        out = orch.decide("挥手", ["wave_hand", "idle"])
        assert out.source == "system2"
        assert out.action == "idle"

    def test_first_sufficient_qualifier_wins_in_order(self):
        """按序探测：第一个置信够格的采信，后续不调用"""
        calls = []
        def q_first(query, actions):
            calls.append("first"); return None  # 未命中
        def q_second(query, actions):
            calls.append("second"); return FastDecision("dance", 0.8, "reflex")
        def q_third(query, actions):
            calls.append("third"); return FastDecision("nod", 0.9, "rule")
        orch = DualProcessOrchestrator(
            fast=[q_first, q_second, q_third], slow=_slow())
        out = orch.decide("x", ["dance", "nod"])
        assert out.action == "dance"
        assert calls == ["first", "second"]  # third 不再调用


class TestSystem2Fallback:
    def test_all_fast_miss_then_system2(self):
        """所有 System 1 未命中 → System 2 兜底"""
        orch = DualProcessOrchestrator(
            fast=[_none_q, _none_q], slow=_slow("lock_open"))
        out = orch.decide("开门", ["lock_open"])
        assert out.source == "system2"
        assert out.action == "lock_open"

    def test_system2_failure_yields_no_decision(self):
        """System 2 也失败（slow 返回 None/无 action）→ no_decision"""
        def broken_slow(query, actions):
            return None
        orch = DualProcessOrchestrator(fast=[_none_q], slow=broken_slow)
        out = orch.decide("x", [])
        assert out.status == "no_decision"

    def test_output_dict_compat(self):
        """as_dict() 与现有决策结果 dict 结构衔接"""
        orch = DualProcessOrchestrator(fast=[_qd("light_on", 0.9)], slow=_slow())
        out = orch.decide("开灯", ["light_on"])
        d = out.as_dict()
        assert d["action"] == "light_on"
        assert d["status"] == "ok"
        assert d["_decision_source"] == "system1:rule"


class TestConfiguration:
    def test_invalid_threshold_rejected(self):
        """非法阈值（≤0 或 >1）拒绝"""
        with pytest.raises(ValueError):
            DualProcessOrchestrator(fast=[], slow=_slow(), fast_confidence_threshold=0)
        with pytest.raises(ValueError):
            DualProcessOrchestrator(fast=[], slow=_slow(), fast_confidence_threshold=1.5)
