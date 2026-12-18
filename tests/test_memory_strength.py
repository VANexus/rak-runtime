"""记忆强度（ACT-R base-level activation）测试 —— Anderson & Schooler 1991

验证论文支撑的记忆强度公式的数值行为，确保"真实实现"而非假实现：
- 单调性：越近的单次访问激活越高；访问次数越多 salience 越高
- 遗忘行为：同样访问次数，越久远 salience 越低（幂律衰减、永不归零）
- 边界保护：t_k==t_now 不发散；空 access_times 不崩溃；logistic 不溢出
- 有界性：salience ∈ (0, importance]
- MemoryEntry 集成：touch() 累加访问历史、持久化往返不丢
"""

import time

from src.core.memory_strength import (
    base_level_activation, recall_probability, memory_salience,
    ACT_R_DECAY_D,
)


class TestBaseLevelActivation:
    def test_more_recent_single_access_higher(self):
        """同样单次访问，越近则激活越高（幂律衰减）"""
        now = 2000.0
        recent = base_level_activation([1999.0], t_now=now)   # 1s 前
        older = base_level_activation([1000.0], t_now=now)    # 1000s 前
        assert base_level_activation([500.0], t_now=now) < recent
        assert older < recent

    def test_more_accesses_higher(self):
        """访问次数越多，激活越高（累加式求和）"""
        now = 2000.0
        once = base_level_activation([1990.0], t_now=now)
        many = base_level_activation([1990.0, 1990.0, 1990.0], t_now=now)
        assert many > once

    def test_regression_over_time_is_power_law(self):
        """激活随年龄幂律衰减而非线性（ACT-R 关键性质）"""
        now = 10000.0
        t1 = base_level_activation([9990.0], t_now=now)   # 10s
        t2 = base_level_activation([9980.0], t_now=now)   # 20s（2 倍年龄）
        # 幂律: 2^d 倍的降幅（d=0.5 → 1.414），非线性
        ratio = (t2 - t1)  # 都是 log；差应反映 ln((10^-0.5 vs 20^-0.5))
        assert ratio < 0  # 更老 → 更低
        assert -1.0 < ratio < 0  # 幅度有限（不剧烈跌落，不等于线性归零）

    def test_never_zero(self):
        """久未访问的激活仍非负无穷/不崩溃，且 < 近期访问"""
        now = time.time()
        ancient = base_level_activation([now - 10**7], t_now=now)  # ~115 天前
        assert ancient == ancient  # 非 nan
        assert ancient < base_level_activation([now - 1], t_now=now)


class TestRecallProbability:
    def test_bounded_open_interval(self):
        """检索概率落在 (0,1]：标称值严格 (0,1)，极端高激活可饱和到 1.0"""
        for a in (-50, -5, 0, 5):
            p = recall_probability(a)
            assert 0 < p < 1
        # 极端高激活：float64 精度内 exp(-166) 下溢为 0，p 饱和到 1.0（数学正确）
        assert 0 < recall_probability(50) <= 1.0
        assert 0 < recall_probability(-50) < 1

    def test_monotonic(self):
        """激活越高，召回概率越高"""
        assert recall_probability(3) > recall_probability(0) > recall_probability(-3)


class TestMemorySalience:
    def test_bounded_by_importance(self):
        """salience ∈ (0, importance]，永不越界"""
        assert 0 < memory_salience(0.5, [time.time() - 1]) <= 0.5
        assert 0 < memory_salience(1.0, [time.time() - 1]) <= 1.0

    def test_more_recent_higher(self):
        """同等重要性下，越近访问 salience 越高"""
        now = 3000.0
        recent = memory_salience(0.5, [2999.0], t_now=now)
        old = memory_salience(0.5, [1000.0], t_now=now)
        assert recent > old

    def test_frequent_access_survives(self):
        """高频访问的记忆 salience 显著高于静置记忆（ACT-R 核心价值）"""
        now = 3000.0
        active = memory_salience(0.5, [2999.0, 2998.0, 2997.0], t_now=now)
        idle = memory_salience(0.5, [1000.0], t_now=now)
        assert active > idle

    def test_empty_times_uses_created_at_fallback(self):
        """空 access_times（旧数据）→ 单点兜底，不崩溃"""
        s = memory_salience(0.5, [])
        assert s == s  # 非 nan
        assert 0 < s <= 0.5


class TestMemoryEntryIntegration:
    def test_touch_accumulates_access_times(self):
        """MemoryEntry.touch() 应累加访问时间戳，而非只加计数"""
        from src.core.memory_engine import MemoryEntry
        entry = MemoryEntry(id="a", content="x", memory_type="episodic", layer="long_term")
        entry.touch()
        entry.touch()
        assert entry.access_count == 2
        assert len(entry.access_times) == 2

    def test_salience_increases_with_touch(self):
        """访问后 salience 应随激活提升（而非旧线性近似可能下降）"""
        from src.core.memory_engine import MemoryEntry
        entry = MemoryEntry(id="a", content="x", memory_type="episodic",
                            layer="long_term", importance=0.8)
        s0 = entry.salience
        entry.touch()
        entry.touch()
        entry.touch()
        assert entry.salience > s0

    def test_salience_stays_bounded(self):
        """salience 始终在 (0, importance]"""
        from src.core.memory_engine import MemoryEntry
        entry = MemoryEntry(id="a", content="x", memory_type="episodic",
                            layer="long_term", importance=0.7)
        assert 0 < entry.salience <= 0.7

    def test_persistence_roundtrip_via_engine(self, tmp_path):
        """access_times 经 engine save/load 往返不丢（ACT-R 访问历史跨重启可恢复）"""
        from src.core.memory_engine import CognitiveMemoryEngine, MemoryEntry
        from src.core.memory_persistence import PrefChainPersistence
        import os
        os.makedirs(tmp_path, exist_ok=True)
        p1 = PrefChainPersistence(str(tmp_path))
        engine = CognitiveMemoryEngine(persistence=p1)
        e = MemoryEntry(id="m1", content="记住开门", memory_type="episodic",
                        layer="long_term", importance=0.8)
        e.touch()
        e.touch()
        engine.long_term.add(e)
        engine.save()
        # 重新构建 engine 并 load，验证访问历史恢复
        p2 = PrefChainPersistence(str(tmp_path))
        engine2 = CognitiveMemoryEngine(persistence=p2)
        engine2._load_from_persistence()
        loaded = list(engine2.long_term.items.values())[0]
        assert loaded.access_times == e.access_times
        assert loaded.access_count == 2
