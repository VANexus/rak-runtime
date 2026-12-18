# 全新认知内核设计（第二代 — 论文支撑 / 去魔法数字 / 多学科严谨化）

- **日期**：2026-08-20
- **范围**：在已接线的新生代内核（8-11 spec 落地的 agent loop / A2A / FastMCP / 心跳）之上，做**深度智能化改造**。不推翻接线成果，逐个模块做"论文支撑 + 去写死魔法数字 + 多学科严谨化"。
- **前置目标**：`/goal` 已设 —— 让内核更具智能、更具呼吸感；每个模块有前沿文献支撑；避免 mock、避免魔法数字；深入神经科学、认知心理学等跨学科。
- **用户确认的策略**：
  1. **渐进改造现有内核**（保留可运行内核 + 316 测试绿门禁，逐模块重写，每次可验证）
  2. **决策 + 记忆先行**（两大"智能"支柱最先变聪明）
  3. **弃手搓相似度**（用户："语义缓存完全没用"、"没有任何 agent 有本地缓存"、"生活中怎么可能每次关键词命中"）
  4. **动作空间不写死 python**（应由硬件约束 + 可 OTA 动态决定）
  5. **模型不内嵌**（部署时自选，不在代码/文档里钉死某个模型名）

---

## 1. 愿景重述：这个内核的本质

用户给了最本质的一句话校准，必须写进设计：

> **"这个是 claude code 一样的内核 runtime，没有任何一个 agent 有本地缓存吧？RAG、LLM wiki 这些也都不是缓存。"**

-> 内核的价值**不在"本地缓存省 LLM 调用"**（伪需求——真实世界没有高频重复查询），
-> 而在 **① 低延迟地把 LLM/认知能力接到硬件动作上；② 有"呼吸感"的生命体状态；③ 每个学习子系统的学术严谨性**。

因此本设计的**总纲**：
- ~~语义缓存作为卖点~~ → 降级为可选、默认关闭的快速通道，不再作为设计核心（诚实面对 baseline 实证：harness 未赢 bare_llm）
- 记忆/决策/情绪等认知模块 → 用神经科学/认知心理学/决策理论的**有据公式**重写，去魔法数字
- 动作空间 → 硬件约束 + OTA 动态驱动
- 低延迟 → 流式决策、投机执行、System1/2 分层（论文支撑）

---

## 2. 设计原则（从用户反思提炼，硬性）

| # | 原则 | 用户依据 |
|---|------|---------|
| P1 | **论文/理论支撑**：每个公式、每个阈值必须有命名的、有出处的常量，不裸写数字 | "每个模块都需要去找前沿文献来真实实现" |
| P2 | **去魔法数字**：所有系数/阈值 → 显式常量 + 来源注释（论文/理论 + 参数含义） | "避免魔法数字" |
| P3 | **动作空间由硬件约束 + OTA 决定**，不写死在 python 模块级常量 | "受限动作集不应该写死到 python 脚本里，他应该被硬件约束+可OTA" |
| P4 | **诚实面对伪需求**：缓存类优化不再作为核心卖点 | "语义缓存完全没用" |
| P5 | **模型不内嵌**：不钉死模型名 | "模型不会内嵌，到时候只是自选" |
| P6 | **不 mock**：真实实现，可降级但不可假 | "避免mock" |
| P7 | **每次改造可验证**：全量测试门禁保持绿；单点小 diff | "渐进改造" |

---

## 3. 记忆系统改造（论文支撑最完整的一块）

### 3.1 现状问题（memory_engine.py 已核实）

```python
# MemoryEntry
decay_rate: float = 0.01          # 写死
# salience
freshness = max(0.1, 1.0 - age_hours * decay_rate)   # 线性近似 —— ≠ 真实遗忘曲线
frequency = min(1.0, access_count * 0.1)             # 只存计数，丢失访问时间序列
```

**三个结构性缺陷**：
1. 遗忘用**线性近似**，而实证遗曲线是**幂律**（Ebbinghaus 1885; Wickelgren 1972; Wixted 2007）
2. 只存 `last_accessed` + `access_count`，**无法计算 ACT-R 累加式激活**（需要每次访问时间序列）
3. `importance`/`decay_rate` 是人为赋值，不是从记忆行为导出

### 3.2 论文支撑的目标设计

**(a) 记忆强度 = ACT-R base-level activation**（Anderson & Schooler 1991; Anderson et al. 1998）

```
A(i) = ln( Σ_k (t_now − t_k)^(−d) )          # d ≈ 0.5（Anderson 参数）
P(recall) = 1 / (1 + e^(−(A − τ)/s))          # τ 检索阈值、s 噪度
```
- `MemoryEntry` 增 `access_times: List[float]`（每次访问时间戳），替代只存 `last_accessed`
- `salience` 用 ACT-R 累加式；检索门槛用 logistic 概率而非写死 `min_importance=0.0`
- 双向兼容：持久化 `access_times` 可缺省，旧数据降级为单次访问

**(b) 复习间隔 = FSRS/SM-2 调度**（用于记忆复述/巩固触发的"何时该复习"）
- SM-2：`EF/interval/repetition` 三态 + `EF' = EF + (0.1−(5−q)(0.08+(5−q)·0.02))`
- 或 FSRS 的 Stability/Retrievability（`R(t,S)=2^(−t/S)`）
- 替代现有"固定 TTL / 随机复习"

**(c) 遗忘曲线 = 幂律**（替代线性）
```
R(t) = (t0 / (t0 + t))^α        # α 需按任务校准，非写死
```

**(d) 记忆巩固两段式（CLS）= 海马缓冲 + 新皮层重放**
- 新信息先写"海马式"快速临时层（稀疏、独立）→ 离线批量重放进 LivingGraph
- 替代现有 `auto_build_from_interaction` 直接改全局图
- SWS/REM 双档：SWS 强化情节/程序性（重放）、REM 促进情绪/语义整合

**(e) 扩散激活 = Collins & Loftus (1975)**
- LivingGraph 扩散激活已有雏形 → 逐跳衰减系数用有来源常量（span loss ≈ 0.2 / fan effect）
- 扇出效应：节点边越多单边越难激活（防图谱过密）

**(f) 情绪调制记忆 = Yerkes-Dodson 倒 U（McGaugh）**
```
mod = k·(1 − |arousal − optimal|·2)     # 倒 U，极端情绪反而抑制巩固
```
- 连到 EmotionState：`surprise/fear/joy` 作为记忆巩固输入的调制，不是各管各

### 3.3 记忆落地优先级（工程顺序，从调研）

1. ACT-R 记忆强度（🧮 公式化高、工作量中）—— **第一刀**
2. FSRS/SM-2 复习间隔（🧮 高、中）
3. Ebbinghaus 幂律遗忘曲线（🧮 高、低）—— 与 1 一起做
4. 睡眠巩固双档 SWS/REM（🧭 中、中）
5. CLS 海马-皮层两段整合（🧭 中、中）
6. 扩散激活参数化 span loss/fan（🧮 中、低）
7. 情绪-记忆倒 U 调制（🧮 低、低）
8. 图谱稀疏化 HTM（🧭 低、高，长线）

---

## 4. 决策内核改造

### 4.1 现状问题（decision_engine.py 已核实）
- 魔法阈值遍布：`0.95/0.85/0.5/0.98/0.05/0.4/0.6/0.7`（置信度、重要性、特征权重）
- 决策顺序是**串行 if 链**（缓存 → CogRec → ActionMemory → 反射弧 → 纠正 → ... → LLM），不是理论化的分层
- 语义缓存（semantic_cache.py `_simple_embed` char n-gram 哈希投影）是**手搓相似度** —— 用户点名弃用
- 动作空间硬编码 `brain.py:DEFAULT_ACTIONS` / `policy_model.py:DEFAULT_ACTION_SPACE`
- StreamMA 流式思想**已部分实现**（decision_engine.py:605 `_try_parse_json` 提前返回）—— 是零散的、凭直觉的，需要系统化成有论文支撑的子系统

### 4.2 论文支撑的目标设计

**(a) System1 / System2 分层决策**（Kahneman, *Thinking Fast and Slow* 2011; 对应现有三层降级）

```
System 1（快、便宜、启发式）：规则/反射 → 动作（确定性、有证据门槛）
   ↳ 不是手搓相似度匹配，而是"确定性状态 → 动作"的映射表 + 硬件约束过滤
System 2（慢、深思、LLM）：复杂/歧义 → 走 agent 内核深思
   ↳ 现 agent_loop 即 System 2，保留
仲裁：置信度评估决定走 System 1 还是 System 2（meta-cognition 已有雏形）
```
- 关键转变：**System 1 不再是"缓存命中"，而是"确定性规则/反射"** —— 这是把"伪需求缓存"降级、把决策分层理论化的正确姿势

**(b) 流式低延迟 = 流式决策 + 投机执行**
- StreamMA 思想保留并系统化（decision_engine.py:605 已有雏形）：头部步骤质量高，JSON 一出现立即返回，TTFT 优化
- 投机执行（speculative execution，用户清单 B-PASTE）：System 1 提前预测动作，System 2 异步验证，验证通过即采信 —— 降低延迟预算
- 用户清单（Staircase Streaming / ChipChat / LTS-VoiceAgent 等）作为方向标注，具体核实待外部检索恢复

**(c) 动作空间动态化 = 硬件约束 + OTA**（用户点名）
- **删除** `brain.py:DEFAULT_ACTIONS` 与 `policy_model.py:DEFAULT_ACTION_SPACE` 的"唯一事实源"地位
- 改为：动作空间 = **硬件能力描述**（`data/capabilities/<device>.json`，可 OTA 下发）∩ 当前可用（设备在线/状态）∩ 安全约束
- 决策时从能力清单动态构建 `available_actions`，而不是模块级常量兜底
- 硬编码常量仅保留为"离线/无配置时的保险默认"，且明确标注

### 4.3 决策落地优先级

1. **动作空间硬件化 + OTA**（P3 用户点名，独立于论文，可立即落地）
2. System1/2 分层重构（把 if 链收拢成两层 + 仲裁）
3. 流式决策 + 投机执行子系统（在现有 StreamMA 雏形上系统化）
4. 语义缓存改为可选、默认关闭（P4 诚实降级）

---

## 5. 防魔法数字方法论（贯穿所有模块）

所有硬编码系数遵循统一制度：
1. **命名常量**：`BASE_LEVEL_DECAY_D = 0.5  # Anderson & Schooler 1991, ACT-R`
2. **来源注释**：每条标注理论/论文出处 + 参数语义
3. **参数可调**：集中到配置（env / config.yaml / capabilities），不散落
4. **校准加载**：运行时读外部校准（如遗忘曲线 α、FSRS 拟合常数），而不是硬编

伪代码规范：
```python
# ❌ 旧：freshness = max(0.1, 1.0 - age*0.01)
# ✅ 新：
ACT_R_DECAY_D = 0.5     # Anderson & Schooler (1991)
def base_level_activation(access_times, t_now):
    return math.log(sum((t_now - tk) ** -ACT_R_DECAY_D for tk in access_times))
```

---

## 6. 测试与验证策略

- **保持全量门禁**：每次模块改造后 `pytest tests/` 全绿（现 316 passed / 1 skipped）
- **每个改造配单测**：新增公式的边界/一致性测试（如遗忘曲线单调性、激活累加性）
- **诚实回归**：对去魔法数字的公式，验证"旧行为在新公式下的合理近似"而非违背直觉
- **benchmark 对拍**：现有四套评测套件（baseline/decision/memory/workflow）作为行为基线

---

## 7. 分阶段落地（迭代，每阶段=spec→实现→验证）

### 里程碑 A：动作空间硬件化 + OTA（决策侧，独立可落地）
1. 引入 `data/capabilities/*.json` 能力描述（可 OTA）
2. 决策链从能力清单动态构建 `available_actions`
3. `DEFAULT_ACTIONS`/`DEFAULT_ACTION_SPACE` 降为"离线保险默认"，标注
4. 保留对外接口签名不变（不破坏 harness/benchmark）

### 里程碑 B：记忆系统第一刀（ACT-R base-level activation + 幂律遗忘）
1. `MemoryEntry.access_times: List[float]`
2. `salience` → ACT-R 累加式 + logistic 检索概率
3. `decay_rate` 线性 → 幂律遗忘曲线
4. 持久化向后兼容

### 里程碑 C：System1/2 分层决策
### 里程碑 D：流式决策 + 投机执行子系统
### 里程碑 E：记忆巩固（FSRS 间隔 + CLS + SWS/REM）
### 里程碑 F：情绪-记忆调制（Yerkes-Dodson）+ 扩散激活参数化

**每里程碑独立验证，绿了才进下一个。**

---

## 8. 风险与已知待核实项

| 项 | 状态 |
|---|-----|
| 用户 9 篇 2026 论文（StreamMA/Staircase/ChipChat/TempoVLA/HANDOFF 等） | 方向已采信，**具体出处待外部检索恢复后核实**（当前 WebSearch 受限）；不虚构引用 |
| τ/s（ACT-R logistic 阈值/噪度）、α（幂律遗忘）| 需按任务校准，先给默认值 + 标注"待校准"，不做假严谨 |
| FSRS 拟合常数（D_slope 等）| 待查 FSRS 官方开源 repo，不凭记忆给数 |
| 语义缓存降级 | 需确认是否要保留 API 层兼容（`get_semantic_cache` 契约），避免破坏调用方 |

---

*本文档为第二代内核设计蓝图。记忆侧（§3）有完整论文支撑；决策侧（§4）骨架已定、论文细节待外部检索恢复后补全。待用户审阅批准各章节后，逐里程碑进入实现。*
