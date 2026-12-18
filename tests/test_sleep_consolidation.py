"""睡眠巩固测试 —— CLS 理论（"高检索性固化 + 低检索性遗忘"）+ 命名常量验证

验证睡眠整合的论文化语义（见 sleep_consolidation.py 常量区注释）：
- 高 salience 的短期记忆 → 迁移到长期（consolidation）
- 低 salience 的长期记忆 → 被遗忘（突触修剪 pruning）
- 命名常量导出正确（去魔法数字）
"""

import time


class TestThresholdConstants:
    def test_named_constants_exported(self):
        """魔法数字已提为命名常量（0.5/0.05/50），不再是裸字面量"""
        from src.core.sleep_consolidation import (
            DEFAULT_CONSOLIDATION_THRESHOLD,
            DEFAULT_PRUNE_THRESHOLD,
            DEFAULT_MAX_CONSOLIDATION,
        )
        assert DEFAULT_CONSOLIDATION_THRESHOLD == 0.5
        assert DEFAULT_PRUNE_THRESHOLD == 0.05
        assert DEFAULT_MAX_CONSOLIDATION == 50

    def test_default_init_uses_constants(self):
        """SleepConsolidation 默认参数引用命名常量（来源显式）"""
        from src.core.sleep_consolidation import SleepConsolidation
        sc = SleepConsolidation()
        assert sc.consolidation_threshold == 0.5
        assert sc.prune_threshold == 0.05


class TestConsolidationBehavior:
    def _make_populated_engine(self, tmp_path):
        """构造带高低 salience 记忆的真实 engine（非 mock）。

        返回 (engine, high_id, low_id)：
        - high: importance 高 + 多次近期访问 → salience 高 → 应被 consolidate
        - low:  importance 低 + 从未访问 → salience 低 → 应被 prune
        """
        from src.core.memory_engine import CognitiveMemoryEngine, MemoryEntry
        from src.core.memory_persistence import PrefChainPersistence
        import os
        os.makedirs(tmp_path, exist_ok=True)
        engine = CognitiveMemoryEngine(persistence=PrefChainPersistence(str(tmp_path)))

        high = MemoryEntry(id="high", content="重要高频",
                           memory_type="episodic", layer="short_term", importance=0.95)
        # 高检索性：秒级近邻的多频访问 → ACT-R 激活高（P_recall → 1）
        now = time.time()
        high.access_times = [now - 1, now - 2, now - 3]
        high.access_count = 3

        low = MemoryEntry(id="low", content="边角低频",
                          memory_type="episodic", layer="long_term", importance=0.05)
        # 低检索性：created_at 远古，无访问 → salience 极低
        low.created_at = now - 10**7
        low.last_accessed = low.created_at

        engine.short_term.add(high)
        engine.long_term.add(low)
        return engine, high, low

    def test_high_salience_consolidated_and_low_pruned(self, tmp_path):
        """一轮 consolidate：
        - high（高 salience）从短期迁移到长期
        - low（低 salience）从长期被遗忘
        """
        from src.core.sleep_consolidation import SleepConsolidation
        engine, high, low = self._make_populated_engine(tmp_path)

        # 前置：high 显著高于 low（ACT-R 检索性差）
        assert high.salience > 0.5          # 高 → 可固化
        assert low.salience < 0.05          # 低 → 该遗忘

        sc = SleepConsolidation(memory_engine=engine)
        result = sc.consolidate()

        # high 已进入长期
        assert "high" in engine.long_term.items
        # low 已从长期移除
        assert "low" not in engine.long_term.items
        assert result.memories_consolidated >= 1

    def test_salience_separation(self, tmp_path):
        """高/低 salience 记忆确实分离（阈值语义成立的前提）"""
        engine, high, low = self._make_populated_engine(tmp_path)
        assert high.salience > low.salience
        # 有界：均在 (0,1]
        assert 0 < high.salience <= 1.0
        assert 0 < low.salience <= 1.0
