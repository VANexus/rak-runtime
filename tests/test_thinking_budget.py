"""自适应计算预算（Thinking Budget）测试 —— DSH「需求难度决定 Token 用量」

验证难度感知预算分配的核心语义：
- 预算随难度单调不减（越高难度越深思考）
- 简单题预算回落到 BUDGET_MIN（不浪费 token —— 呼应"缓存是伪需求/避免浪费"）
- 复杂题预算到 BUDGET_MAX（满配）
- 多分支预算均分且受单分支上限约束（防并发 token 爆炸）
- 难度评估有界 [0,1]，且规则未命中/需工具显著抬升难度
"""

from src.core.thinking_budget import (
    BUDGET_MIN, BUDGET_MAX, estimate_difficulty, budget_for_difficulty,
    branch_budget, decide_single_or_multi,
)


class TestDifficulty:
    def test_bounded_zero_to_one(self):
        """难度始终在 [0,1]"""
        for q in ("", "开灯", "帮我把门打开然后往左转再拍个照并同时放音乐文件处理"):
            d = estimate_difficulty(q, 14)
            assert 0 <= d <= 1

    def test_empty_query_lowest(self):
        """空查询 → 难度 0"""
        assert estimate_difficulty("", 14) == 0.0

    def test_rule_miss_raises_difficulty(self):
        """规则未命中（System 1 未兜住）→ 难度显著抬升"""
        d_miss = estimate_difficulty("开门", 14, rule_miss=True)
        d_hit = estimate_difficulty("开门", 14, rule_miss=False)
        assert d_miss > d_hit

    def test_need_tool_raises(self):
        """需工具 → 难度抬升"""
        assert estimate_difficulty("规划路径", 14, need_tool=True) > \
               estimate_difficulty("规划路径", 14)


class TestBudget:
    def test_monotonic_in_difficulty(self):
        """预算随难度单调不减"""
        prev = -1
        for d in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
            b = budget_for_difficulty(d)
            assert b >= prev
            prev = b

    def test_simple_query_hits_floor(self):
        """难度≈0 → 预算回落到底限 BUDGET_MIN（简单题不浪费）"""
        assert budget_for_difficulty(0.0) == BUDGET_MIN

    def test_complex_query_hits_ceiling(self):
        """难度=1 → 满配 BUDGET_MAX"""
        assert budget_for_difficulty(1.0) == BUDGET_MAX

    def test_budget_in_bounds(self):
        """任何难度预算 ∈ [BUDGET_MIN, BUDGET_MAX]"""
        for d in (0.1, 0.37, 0.55, 0.74, 0.92):
            b = budget_for_difficulty(d)
            assert BUDGET_MIN <= b <= BUDGET_MAX


class TestBranchBudget:
    def test_multi_branch_respects_total(self):
        """多分支预算总和 ≤ 总预算（受并发上限约束）"""
        total = 600
        branches = branch_budget(total, 3)
        assert len(branches) == 3
        assert sum(branches) <= total

    def test_single_branch_gets_all(self):
        """单分支 → 全部分配"""
        assert branch_budget(500, 1) == [500]

    def test_branch_capped_by_max_branch(self):
        """单分支不超过 BUDGET_MAX"""
        for v in branch_budget(5000, 2):
            assert v <= BUDGET_MAX

    def test_decide_multi_only_if_budget_sufficient(self):
        """预算够多分支才分支，否则单链路"""
        assert decide_single_or_multi(2000, 3) is True   # 每支 ~666≥128
        assert decide_single_or_multi(200, 3) is False   # 每支 ~66<128
        assert decide_single_or_multi(1000, 1) is False  # 单分支不分
