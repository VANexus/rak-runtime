"""
记忆强度计算 —— ACT-R base-level activation（Anderson & Schooler 1991）。

依据（记忆系统文献调研，见设计文档 §3.2a）：

    A(i) = ln( Σ_k (t_now − t_k)^(−d) )

其中 t_k 是第 k 次访问该记忆的时间戳，t_now 是当前时刻，d ≈ 0.5 是衰减参数。
记忆越频繁 *且* 越近被访问，激活越高；多次访问是求和而非只取最近一次。

- 越频繁且越近的访问 → 激活越高（幂律加权）
- 久未访问 → 激活随 (age)^(−0.5) 衰减，但**永不归零**（符合记忆持久性）

检索概率用 logistic（sigmoid）映射：
    P(recall) = 1 / (1 + e^(−(A − τ)/s))   →  这里 τ=0, s=RETRIEVAL_NOISE_S

防魔法数字：所有系数为命名常量 + 来源注释；数值稳定性（边界保护）已在实现中处理。
"""

import math
from typing import List, Optional

# ── ACT-R 参数（来源：Anderson & Schooler 1991; Anderson et al. 1998）──
# 衰减指数 d：激活随历史访问时间幂律衰减的指数，Anderson 采用 d ≈ 0.5。
ACT_R_DECAY_D = 0.5
# logistic 检索噪声 s：控制"激活 → 召回概率"曲线的陡峭度（s 越大曲线越平缓）。
# 典型取值 0.2-0.4，此处取 0.3 并标注待按任务校准。
RETRIEVAL_NOISE_S = 0.3
# 最小时间间隔保护：t_k 与 t_now 重合（刚访问）时 (t_now−t_k)^(−d) 会发散，
# 用最小间隔避免除零/无穷。取 1 秒（低于此视为"现在"）。
MIN_TIME_DELTA = 1.0


def _sigmoid(x: float) -> float:
    """数值稳定的 logistic 函数，避免 exp 溢出。

    对 x 很大/很小分别用等价形式，防止 inf/nan。
    """
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    ex = math.exp(x)
    return ex / (1.0 + ex)


def base_level_activation(access_times: List[float],
                          t_now: Optional[float] = None) -> float:
    """ACT-R base-level activation。

    A(i) = ln( Σ_k max(t_now − t_k, MIN_TIME_DELTA)^(−d) )

    Args:
        access_times: 该记忆的每次访问时间戳列表（秒，epoch）。
            空列表时退化为用单点（视为从未访问过，返回接近 0 的低激活）。
        t_now: 当前时间（秒）。默认 time.time()。

    Returns:
        激活值 A。范围：单次越久远→A 越负；越近越频繁→A 越大（可为正）。
    """
    if t_now is None:
        import time
        t_now = time.time()
    if not access_times:
        # 无访问记录：视为唯一一次"访问"发生在远古（返回很低但非零的激活）
        return math.log((10.0 ** 7) ** -ACT_R_DECAY_D)  # ≈ -8.05（约 100 天前单次）
    total = 0.0
    for tk in access_times:
        delta = max(t_now - tk, MIN_TIME_DELTA)
        total += delta ** (-ACT_R_DECAY_D)
    return math.log(total)


def recall_probability(activation: float,
                       noise: float = RETRIEVAL_NOISE_S) -> float:
    """ACT-R 检索概率（logistic 映射）。

    P = 1 / (1 + e^(−A/s))，落在 (0, 1)。

    Args:
        activation: base_level_activation 的结果（或任意激活得分）
        noise: 检索噪声 s（默认 RETRIEVAL_NOISE_S）
    """
    return _sigmoid(activation / noise)


def memory_salience(importance: float,
                    access_times: List[float],
                    t_now: Optional[float] = None) -> float:
    """记忆显著度 = 语义重要性 × 激活召回概率。

    这是 MemoryEntry.salience 的论文支撑版：
    - importance：内容语义重要性（0-1，由写入方给定，非魔法数字）
    - 激活召回概率：ACT-R 累加式激活 → logistic

    返回 (0, importance]，始终非负、有界 —— 保证下游 pruning（阈值为正）
    与检索排序语义稳定。

    Args:
        importance: 记忆内容重要性 [0, 1]
        access_times: 每次访问时间戳列表
        t_now: 当前时间（秒）
    """
    a = base_level_activation(access_times, t_now)
    return importance * recall_probability(a)
