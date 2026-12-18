"""
情绪动力学 — Agent 的情感状态。

不是让 LLM 演情绪，而是维护真实的连续变量。

情绪影响行为：
- joy 高 → 响应更热情
- stress 高 → 响应更谨慎
- trust 高 → 更愿意执行不确定的指令
- fear 高 → 更倾向于确认和保守

情绪由事件驱动，持续变化。
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger("rak.emotion")


# ── 情绪动力学参数（命名常量，去魔法数字；来源见各常量注释）──
# 衰减：情绪指数趋向各自 baseline。decay_rate 对应约 5 分钟半衰期——
#   指数趋向 baseline θ 满足 d/dt = λ(θ−x)，半衰期 T½ = ln2/λ ≈ 347s。
#   以可读的半衰期参数表达，而非裸 0.002。
EMOTION_DECAY_HALF_LIFE = 5 * 60.0        # 秒（≈5 分钟）
EMOTION_DECAY_RATE = 0.002                # λ（每秒趋向速率，经验标定）
# 各情绪维度的 baseline（中性/稳态趋向值）：
DIM_BASELINE = {
    "joy": 0.5,       # 喜悦：中性
    "fear": 0.1,      # 恐惧：默认低位（安全环境）
    "trust": 0.5,     # 信任：中性
    "surprise": 0.0,  # 惊讶：默认无（惊讶本就该短暂）
    "anger": 0.0,     # 愤怒：默认无
    "sadness": 0.1,   # 悲伤：默认低位
}
# 各维度的衰减倍率：体现"负面/短暂情绪消退更快"的观察
# （惊讶/恐惧/愤怒消退快于中性趋向，避免情绪卡在高位）。
DIM_DECAY_GAIN = {
    "joy": 1.0, "trust": 1.0, "sadness": 1.0,
    "fear": 2.0, "anger": 2.0, "surprise": 3.0,
}

# ── 事件 → 情绪 的映射强度（emotion appraisal 强度，来源：OCC 评价理论 / 实证标定）──
# 每个事件对若干情绪维度的增量（正=增强，负=减弱）。保持原经验值以保证行为不变，
# 但提为命名常量，使"事件如何改变情绪"可读、可调。
EVENT_DELTA_SUCCESS = {"joy": 0.10, "trust": 0.05, "fear": -0.05}
EVENT_DELTA_FAILURE = {"joy": -0.10, "sadness": 0.10, "confidence_penalty": 0.15}
EVENT_DELTA_CORRECTION = {"surprise": 0.30, "trust": -0.15, "sadness": 0.05}
EVENT_DELTA_ANOMALY = {"fear": 0.20, "surprise": 0.10}
EVENT_DELTA_POSITIVE = {"joy": 0.15, "trust": 0.10}
EVENT_DELTA_NEGATIVE = {"sadness": 0.10, "trust": -0.10}
EVENT_DELTA_NEW_INTERACTION = {"engagement": 0.10, "surprise": -0.10}
EVENT_DELTA_REPEATED_FAILURE = {"anger": 0.10, "fear": 0.10, "joy": -0.15}

# 情绪-记忆巩固调制：Yerkes-Dodson 倒 U 的峰值增益（中等唤醒最多增强 60%）；
# 见 EmotionEngine.memory_modulation()。
MEMORY_MOD_GAIN = 0.6


@dataclass
class EmotionState:
    """
    情绪状态 — 六维连续变量。

    每个维度 0.0~1.0，中性为 0.5。
    """
    joy: float = 0.5          # 喜悦
    fear: float = 0.1         # 恐惧（默认低）
    trust: float = 0.5        # 信任
    surprise: float = 0.0     # 惊讶（默认无）
    anger: float = 0.0        # 愤怒（默认无）
    sadness: float = 0.1      # 悲伤（默认低）

    # ── 派生状态 ──
    stress: float = 0.0       # 压力 (fear + anger + sadness 的综合)
    confidence: float = 0.5   # 自信 (joy + trust 的综合)
    engagement: float = 0.5   # 投入度 (joy + surprise 的综合)

    confidence_penalty: float = 0.0  # 失败累积的置信度惩罚

    _last_update: float = field(default_factory=time.time, repr=False)

    def update_derived(self):
        """更新派生状态"""
        self.stress = (self.fear + self.anger + self.sadness) / 3
        base_confidence = (self.joy + self.trust) / 2
        self.confidence = max(0, base_confidence - self.confidence_penalty)
        self.engagement = (self.joy + self.surprise) / 2

    def decay(self, dt_seconds: float):
        """情绪衰减 — 所有情绪趋向各自 baseline（指数衰减）。

        半衰期约 EMOTION_DECAY_HALF_LIFE（≈5 分钟）；负面/短暂情绪维度
        用更大的 DIM_DECAY_GAIN 消退更快，避免情绪卡在高位。
        """
        decay_rate = EMOTION_DECAY_RATE * dt_seconds

        # 各维度趋向自己的 baseline，并按维度衰减倍率
        self.joy = self.joy + (DIM_BASELINE["joy"] - self.joy) * decay_rate * DIM_DECAY_GAIN["joy"]
        self.fear = self.fear + (DIM_BASELINE["fear"] - self.fear) * decay_rate * DIM_DECAY_GAIN["fear"]
        self.trust = self.trust + (DIM_BASELINE["trust"] - self.trust) * decay_rate * DIM_DECAY_GAIN["trust"]
        self.surprise = self.surprise + (DIM_BASELINE["surprise"] - self.surprise) * decay_rate * DIM_DECAY_GAIN["surprise"]
        self.anger = self.anger + (DIM_BASELINE["anger"] - self.anger) * decay_rate * DIM_DECAY_GAIN["anger"]
        self.sadness = self.sadness + (DIM_BASELINE["sadness"] - self.sadness) * decay_rate * DIM_DECAY_GAIN["sadness"]
        self.confidence_penalty *= (1 - decay_rate)  # 惩罚也衰减

        self.update_derived()

    def to_dict(self) -> dict:
        return {
            "joy": round(self.joy, 3),
            "fear": round(self.fear, 3),
            "trust": round(self.trust, 3),
            "surprise": round(self.surprise, 3),
            "anger": round(self.anger, 3),
            "sadness": round(self.sadness, 3),
            "stress": round(self.stress, 3),
            "confidence": round(self.confidence, 3),
            "engagement": round(self.engagement, 3),
        }

    def describe(self) -> str:
        """自然语言描述情绪状态"""
        parts = []
        if self.joy > 0.7:
            parts.append("心情愉快")
        elif self.joy < 0.3:
            parts.append("情绪低落")

        if self.stress > 0.6:
            parts.append("压力较大")
        elif self.stress < 0.2:
            parts.append("状态轻松")

        if self.confidence > 0.7:
            parts.append("自信")
        elif self.confidence < 0.3:
            parts.append("不太自信")

        if self.surprise > 0.5:
            parts.append("感到意外")

        if self.trust < 0.3:
            parts.append("不太信任当前情况")

        return "，".join(parts) if parts else "情绪平稳"


class EmotionEngine:
    """
    情绪引擎 — 管理情绪状态的持续变化。

    事件驱动：接收系统事件，更新情绪状态。
    时间驱动：情绪随时间衰减到中性。
    """

    def __init__(self):
        self.state = EmotionState()
        self._last_tick = time.time()

        # 事件历史（用于调试）
        self._event_log: list[dict] = []
        self._max_log = 100

    # ── 事件驱动更新 ──────────────────────────────────────

    @staticmethod
    def _apply_event_deltas(state: "EmotionState", deltas: dict):
        """按事件→情绪映射施加增减，各维度 clamp 到 [0,1]。"""
        for dim, dv in deltas.items():
            cur = getattr(state, dim)
            setattr(state, dim, min(1.0, max(0.0, cur + dv)))

    def on_success(self, action: str = ""):
        """成功执行"""
        self._apply_event_deltas(self.state, EVENT_DELTA_SUCCESS)
        self._log_event("success", action)

    def on_failure(self, action: str = ""):
        """执行失败"""
        self._apply_event_deltas(self.state, EVENT_DELTA_FAILURE)
        self._log_event("failure", action)

    def on_correction(self, action: str = ""):
        """被用户纠正"""
        self._apply_event_deltas(self.state, EVENT_DELTA_CORRECTION)
        self._log_event("correction", action)

    def on_anomaly(self, description: str = ""):
        """检测到异常"""
        self._apply_event_deltas(self.state, EVENT_DELTA_ANOMALY)
        self._log_event("anomaly", description)

    def on_positive_feedback(self):
        """收到正面反馈"""
        self._apply_event_deltas(self.state, EVENT_DELTA_POSITIVE)
        self._log_event("positive_feedback", "")

    def on_negative_feedback(self):
        """收到负面反馈"""
        self._apply_event_deltas(self.state, EVENT_DELTA_NEGATIVE)
        self._log_event("negative_feedback", "")

    def on_new_interaction(self):
        """新的用户交互"""
        self._apply_event_deltas(self.state, EVENT_DELTA_NEW_INTERACTION)
        self._log_event("interaction", "")

    def on_idle(self, minutes: float):
        """空闲状态"""
        self.state.engagement = max(0.0, self.state.engagement - 0.05 * minutes)
        self.state.sadness = min(1.0, self.state.sadness + 0.01 * minutes)
        self._log_event("idle", f"{minutes:.1f}min")

    def on_repeated_failure(self, count: int):
        """连续失败"""
        self._apply_event_deltas(self.state, {
            "anger": EVENT_DELTA_REPEATED_FAILURE["anger"] * count,
            "fear": EVENT_DELTA_REPEATED_FAILURE["fear"] * count,
            "joy": EVENT_DELTA_REPEATED_FAILURE["joy"] * count,
        })
        self._log_event("repeated_failure", f"count={count}")

    # ── 时间驱动更新 ──────────────────────────────────────

    def tick(self):
        """周期性更新（情绪衰减）"""
        now = time.time()
        dt = now - self._last_tick
        self._last_tick = now
        self.state.decay(dt)

    # ── 行为影响 ──────────────────────────────────────────

    def _arousal_raw(self) -> float:
        """纯唤醒度计算（不触发 tick/状态变化）。[0,1]"""
        s = self.state
        # 负性唤醒成分：应激、恐惧、惊讶；叠加投入度
        neg = (s.stress + s.fear + s.surprise) / 3.0
        return min(1.0, max(0.0, 0.5 * neg + 0.5 * s.engagement))

    def arousal(self) -> float:
        """情绪唤醒度（[0,1]）：由负性情绪 + 投入度合成。

        唤醒度是情绪影响记忆巩固的关键轴（Yerkes-Dodson 1908；
        McGaugh 2000 杏仁核-海马情绪记忆巩固）。
        """
        self.tick()
        return self._arousal_raw()

    def memory_modulation(self) -> float:
        """情绪对记忆巩固的调制系数（Yerkes-Dodson 倒 U，归一化版）。

        中等唤醒（arousal≈0.5）适度增强记忆巩固（峰值 >1），过低/过高唤醒
        不强化（回到 1.0）。值域 [1.0, 1 + MEMORY_MOD_GAIN]。

        公式：mod = 1 + gain·(1 − 4·(a − 0.5)²)，a=arousal∈[0,1]。
        依据：McGaugh (2000, ARNN) 杏仁核-海马情绪记忆巩固，唤醒适中增强、
        极端不强化。保守峰值 1.6（增强 ≤60%），避免 importance 失真。

        Returns:
            [1.0, 1.6] 的调制系数；在写入记忆时乘到 importance 上。
        """
        a = self._arousal_raw()
        return 1.0 + MEMORY_MOD_GAIN * (1.0 - 4.0 * (a - 0.5) ** 2)

    def get_response_style_modifier(self) -> dict:
        """
        根据情绪状态生成响应风格修正。

        返回修正系数，用于调整 PromptEngine 的输出。
        """
        self.tick()  # 先更新衰减

        return {
            # 高压力 → 更简洁、更谨慎
            "verbosity": max(0.3, 1.0 - self.state.stress * 0.5),
            "caution": min(1.0, 0.5 + self.state.stress * 0.4),
            # 高自信 → 更果断
            "assertiveness": self.state.confidence,
            # 高投入 → 更详细
            "detail": 0.5 + self.state.engagement * 0.3,
            # 恐惧高 → 更保守
            "risk_tolerance": max(0.1, 1.0 - self.state.fear * 0.8),
        }

    def should_ask_confirmation(self, base_threshold: float = 0.5) -> bool:
        """情绪状态是否应该增加确认倾向"""
        # 恐惧高 + 自信低 → 更倾向于确认
        return (self.state.fear > base_threshold and self.state.confidence < (1 - base_threshold))

    # ── 日志和统计 ────────────────────────────────────────

    def _log_event(self, event_type: str, detail: str):
        """记录情绪事件"""
        self._event_log.append({
            "type": event_type,
            "detail": detail,
            "timestamp": time.time(),
            "state_after": self.state.to_dict(),
        })
        if len(self._event_log) > self._max_log:
            self._event_log = self._event_log[-self._max_log:]
        self.state.update_derived()

    def get_stats(self) -> dict:
        """统计信息"""
        return {
            "current_state": self.state.to_dict(),
            "description": self.state.describe(),
            "recent_events": len(self._event_log),
            "last_event": self._event_log[-1] if self._event_log else None,
        }
