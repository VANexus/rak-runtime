"""
自适应计算预算（Thinking Budget）—— 按需求难度分配思考 token 用量

设计依据：DSH 思路（DeepSeek 未公开），核心主张「由需求难度决定 Token 使用量」。
与传统固定 max_tokens 不同，本模块让**简单诉求少思考、复杂诉求深思考**，
从源头减少 LLM 浪费（呼应对本项目"缓存是伪需求、避免浪费"的反思）。

难度评估（estimate_difficulty，返回 [0,1]）：
- 查询长度（越长越复杂，但用 sublinear 避免线性放大简单长句）
- 需工具/多步信号（动作集推理、歧义词）
- 规则/缓存未命中（达到这里说明 System 1 没兜住 → 高难度）
（这些输入正是能力/记忆/情绪已建模块的消费点。）

预算分配（budget_for_difficulty）：
    budget = B_min + (B_max − B_min) · difficulty^k
  k 为"简单快速回落"指数：简单题预算迅速逼近 B_min，避免简单题也吃大预算。
  B_min/B_max 为可配置上下界（默认 128/1024，防魔法数字）。

分支预算（branch_budget）：
  多链路分支下给每个分支分配预算，同时受 total_budget 约束（控制并发总上限，
  防多分支并发导致 token 爆炸）
"""

import math
from typing import List

# ── 预算参数（命名常量，来源：经验标定；防魔法数字）──
BUDGET_MIN = 128        # 最低思考 token（简单题）
BUDGET_MAX = 1024       # 最高思考 token（复杂题）
BUDGET_EXPONENT = 1.5   # 难度→预算的增长指数（>1 让简单题快速回落到底限）
# 难度权重：各信号对难度分的贡献（和为 1 附近，可标定）
W_LENGTH = 0.4          # 查询长度权重
W_SIGNAL = 0.6          # 需工具/歧义信号权重

# 歧义/复杂信号关键词（命中即抬升难度；可扩展）
_COMPLEXITY_KEYWORDS = (
    "和", "并", "然后", "先", "再", "如果", "当", "需要", "考虑",
    "应该", "是否", "怎么", "为什么", "处理", "规划",
)


def estimate_difficulty(query: str, len_actions: int,
                        need_tool: bool = False,
                        rule_miss: bool = False) -> float:
    """估计查询难度（[0,1]）。0=极简单，1=极复杂。

    Args:
        query: 用户输入
        len_actions: 受控动作数（动作空间越大，决策面越大）
        need_tool: 是否需工具/多步
        rule_miss: 规则/缓存是否未命中（System 1 未兜住 → 高难度）
    """
    if not query:
        return 0.0

    # 长度信号：sublinear（√），避免线性放大简单长句
    len_signal = math.sqrt(min(len(query), 80)) / math.sqrt(80)

    # 信号信号：歧义词 / 多动作 / 需工具 / 规则未命中
    keyword_hit = any(kw in query for kw in _COMPLEXITY_KEYWORDS)
    signal = 0.0
    if keyword_hit:
        signal += 0.35
    if len_actions > 14:
        signal += 0.15
    if need_tool or rule_miss:
        signal += 0.5
    signal = min(1.0, signal)

    difficulty = W_LENGTH * len_signal + W_SIGNAL * signal
    return min(1.0, max(0.0, difficulty))


def budget_for_difficulty(difficulty: float,
                          budget_min: int = BUDGET_MIN,
                          budget_max: int = BUDGET_MAX,
                          exponent: float = BUDGET_EXPONENT) -> int:
    """由难度分配思考 token 预算（连续、单调）。

    budget = budget_min + (budget_max - budget_min) * difficulty^exponent
    """
    d = min(1.0, max(0.0, difficulty))
    span = budget_max - budget_min
    return int(budget_min + span * (d ** exponent))


def branch_budget(total_budget: int, n_branches: int,
                  max_branch: int = BUDGET_MAX) -> List[int]:
    """多链路分支的预算分配：均分但受单分支上限约束。

    Args:
        total_budget: 本次多分支决策的总预算（并发上限）
        n_branches: 分支数
        max_branch: 单分支上限

    Returns:
        每分支预算列表（len=n_branches）。n_branches<=1 → [total]。
    """
    if n_branches <= 1:
        return [total_budget]
    per = min(max_branch, total_budget // n_branches)
    return [per] * n_branches


def decide_single_or_multi(total_budget: int, n_branches: int) -> bool:
    """当前是否值得多链路分支（预算充足才值得并行探索）。

    简单启发：分支价值需覆盖并发成本——总预算足够容纳多条分支时才分支。
    """
    if n_branches <= 1:
        return False
    # 每分支至少能分到 BUDGET_MIN 才值得多分支
    return (total_budget // n_branches) >= BUDGET_MIN
