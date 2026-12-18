"""双系统决策器（System1System2Decider）测试

验证 DecisionEngine 现有快速路径接入双系统编排后的行为：
- System 1（CogRec/ActionMemory/反射弧）高置信命中 → 直接返回，不触达 System 2
- System 1 全 miss / 置信不足 → fall 到 System 2（agent 深思）
- env RAK_DUAL_PROCESS 控制 run_brain 是否走双系统路径（默认关，兼容原 decide）

用可控 engine（提供与 DecisionEngine 同构的快速路径接口）测编排，不依赖真实 LLM。
注意 _cogrec/_action_mem 闭包在 decide() 时才调用 engine 方法，故受控对象必须
带同名方法（模拟真实 DecisionEngine 的模块级 _get_* 单例）。
"""

import os
from unittest.mock import patch

from src.core.system12 import System1System2Decider, dual_process_enabled, REFLEX_CONFIDENCE


class _ControlledEngine:
    """与 DecisionEngine 快速路径接口同构的受控替身。"""
    def __init__(self, cog=None, am=None, reflex=None, agent=None):
        self._cog = cog
        self._am = am
        self._reflex_result = reflex
        self._agent_result = agent

    # 模拟 DecisionEngine 内通过模块级 _get_*() 取得的单例访问
    def _get_cog_rec(self):
        return self._cog

    def _get_action_memory(self):
        return self._am

    def _reflex_path(self, query, available_actions):
        return self._reflex_result

    def _build_fallback_prompt(self, available_actions):
        return "system prompt"

    def _agent_decide(self, query, available_actions, system_prompt, user_msg, trace_id):
        return self._agent_result


class _CogRec:
    def __init__(self, result):
        self._result = result
    def match(self, query, actions):
        return self._result


class _ActionMemory:
    def __init__(self, result):
        self._result = result
    def replay(self, query, actions, **kw):
        return self._result


def _decider(engine, threshold=0.5):
    return System1System2Decider(engine, fast_confidence_threshold=threshold)


class TestSystem1System2:
    def test_cogrec_high_conf_hit_returns_fast(self):
        """CogRec 高置信命中 → System 1 直接返回，System 2 不触达"""
        agent_called = []
        def agent(q, actions, **kw):
            agent_called.append(1)
            return {"action": "should_not_be_used", "confidence": 0.9}
        cog = _CogRec({"action": "light_on", "confidence": 0.9, "params_json": "{}"})
        engine = _ControlledEngine(cog=cog, agent=agent)
        out = _decider(engine).decide("开灯", ["light_on"])
        assert out.source == "system1:cogrec"
        assert out.action == "light_on"
        assert agent_called == []  # System 2 未触达

    def test_reflex_hit_maps_to_085(self):
        """反射弧命中 → 置信映射为 REFLEX_CONFIDENCE"""
        engine = _ControlledEngine(reflex={"action": "emergency_stop", "params_json": "{}"})
        out = _decider(engine).decide("停", ["emergency_stop"])
        assert out.source == "system1:reflex"
        assert out.action == "emergency_stop"
        assert out.confidence == REFLEX_CONFIDENCE

    def test_all_system1_miss_falls_to_system2(self):
        """CogRec/ActionMemory/反射弧全 miss → System 2 深思兜底"""
        engine = _ControlledEngine(agent={"action": "move_forward", "confidence": 0.6})
        out = _decider(engine).decide("前进", ["move_forward"])
        assert out.source == "system2"
        assert out.action == "move_forward"

    def test_low_conf_cogrec_falls_through(self):
        """CogRec 置信 < 门槛 → 不采信，探测后续 ActionMemory 命中"""
        cog = _CogRec({"action": "dance", "confidence": 0.3, "params_json": "{}"})
        am = _ActionMemory({"action": "nod", "confidence": 0.95, "params_json": "{}"})
        engine = _ControlledEngine(cog=cog, am=am,
                                   agent={"action": "idle", "confidence": 0.6})
        out = _decider(engine).decide("x", ["dance", "nod", "idle"])
        assert out.source == "system1:action_memory"
        assert out.action == "nod"


class TestRunBrainSwitch:
    def test_dual_process_default_off(self):
        """未设 RAK_DUAL_PROCESS → 双系统路径关闭（走原 decide）"""
        os.environ.pop("RAK_DUAL_PROCESS", None)
        assert dual_process_enabled() is False

    def test_dual_process_on_when_env_set(self, monkeypatch):
        """RAK_DUAL_PROCESS=1 → 双系统路径启用"""
        monkeypatch.setenv("RAK_DUAL_PROCESS", "1")
        assert dual_process_enabled() is True

    def test_run_brain_uses_dual_when_on(self, monkeypatch):
        """run_brain 在开关开启时返回双系统结果"""
        monkeypatch.setenv("RAK_DUAL_PROCESS", "1")
        from src.harness.brain import run_brain
        # 注入一个经系统1能稳定命中的 decision，验证双系统路径被真实调用
        cog = _CogRec({"action": "light_on", "confidence": 0.9, "params_json": "{}"})
        engine = _ControlledEngine(cog=cog)
        with patch("src.core.decision_engine.DecisionEngine", return_value=engine):
            result = run_brain("开灯", available_actions=["light_on"])
        assert result["action"] == "light_on"
        assert result.get("_decision_source", "").startswith("system1:")
