"""
决策引擎（Decision Engine）— 前额叶皮层

核心职责：
1. 接收感知输入（文本/状态），输出可执行动作
2. 注入自我认知 + 用户画像 + 情绪状态 + 记忆联想，让 LLM 拥有"生命感"
3. 四层决策：语义缓存 → 元认知评估 → LLM 深思 → 规则引擎
4. 置信度驱动：不确定时主动询问，而非硬答
5. 需求驱动：内部需求影响行为，不只是被动响应

纯 Agent 工程：零本地推理，全部依赖外部 LLM API。
"""

import json
import os
import logging
import threading
import time
from typing import List, Dict, Optional

logger = logging.getLogger(__name__)

from src.core._utils import get_model, thinking_extra

# ── 记忆 importance 基线（命名常量，去魔法数字）──
# 记录决策记忆时的基础重要性；再由情绪唤醒调制（McGaugh 2000 情绪记忆巩固）。
SUCCESS_MEMORY_IMPORTANCE = 0.6      # 成功决策：较重要
FAILURE_MEMORY_IMPORTANCE = 0.4      # 失败决策：次重要（动作轨迹仍值得记）
TEXT_DECISION_IMPORTANCE = 0.7       # 语音/文本指令分解：明确指令较高重要


def _emotional_importance(base: float) -> float:
    """用当前情绪唤醒度调制记忆 importance（Yerkes-Dodson 倒 U，归一化）。

    中等唤醒（情绪投入）增强巩固、极端唤醒不强化；情绪引擎不可用时返回基线
    （优雅降级，不因单组件故障改变记忆写入）。
    """
    emo = _get_emotion_engine()
    if emo is None:
        return base
    try:
        mod = emo.memory_modulation()   # ∈ [1.0, 1+MEMORY_MOD_GAIN]
        return min(1.0, base * mod)
    except Exception:
        return base

# ========== 延迟初始化 ==========

_memory_engine = None
_llm_client = None
_semantic_cache = None
_prompt_engine = None
_learning_loop = None
_meta_cognition = None
_user_model = None
_self_model = None
_need_engine = None
_memory_stream = None
_emotion_engine = None
_emotion_perception = None
_living_graph = None
_inner_loop = None
_conversation_state = None
_cog_rec = None
_action_memory = None
_prompt_evolution = None
_safety_governance = None
_world_model = None
_proactive_engine = None
_sleep_consolidation = None
_policy_model = None
_agentic_rag = None
_super_memory = None
_memory_graph = None
_init_lock = threading.RLock()  # 可重入锁：_get_* 内部存在嵌套 _get_* 调用


def _data_dir() -> str:
    """
    持久化数据目录的唯一事实源。

    默认 <repo>/data；设 RAK_DATA_DIR 覆盖（实验隔离、容器卷挂载）。
    所有 _get_* 单例的 persist 路径都从这里派生，确保 baseline 对比等
    平行实验能用独立数据目录而不污染线上缓存/规则/记忆。
    """
    return os.environ.get("RAK_DATA_DIR") or os.path.join(
        os.path.dirname(__file__), "..", "..", "data")


def _get_memory_engine():
    global _memory_engine
    if _memory_engine is not None:
        return _memory_engine if _memory_engine is not False else None
    with _init_lock:
        if _memory_engine is not None:  # double-check
            return _memory_engine if _memory_engine is not False else None
        try:
            from src.core.memory_engine import CognitiveMemoryEngine
            # 创建持久化管理器（偏好链：Postgres → Redis → SQLite/JSON）
            persistence = None
            try:
                from src.core.memory_persistence import PrefChainPersistence
                data_dir = os.path.join(_data_dir(), "memory")
                persistence = PrefChainPersistence(data_dir)
                logger.info("持久化记忆管理器初始化成功（%s）", persistence.backend_name)
            except Exception as e:
                logger.warning("持久化管理器初始化失败（纯内存模式）: %s", e)

            _memory_engine = CognitiveMemoryEngine(persistence=persistence)
            logger.info("认知记忆引擎初始化成功")
        except Exception as e:
            logger.warning("记忆引擎初始化失败: %s", e)
            _memory_engine = False
    return _memory_engine if _memory_engine is not False else None


def save_all_memories():
    """保存所有记忆和缓存到持久化存储（关闭时调用）"""
    # 保存记忆
    engine = _get_memory_engine()
    if engine:
        try:
            engine.save()
            logger.info("[Memory] 全量持久化完成")
        except Exception as e:
            logger.warning("[Memory] 全量持久化失败: %s", e)
    # 保存缓存
    cache = _get_semantic_cache()
    if cache:
        try:
            cache.save()
        except Exception as e:
            logger.warning("[Cache] 缓存持久化失败: %s", e)
    # CogRec, ActionMemory, PromptEvolution 在每次更新时已自动持久化


def _get_llm_client():
    global _llm_client
    if _llm_client is not None:
        return _llm_client if _llm_client is not False else None
    with _init_lock:
        if _llm_client is not None:  # double-check
            return _llm_client if _llm_client is not False else None
        try:
            from src.core._utils import make_llm_client
            _llm_client = make_llm_client(timeout=15.0)
            logger.info("Anthropic LLM 客户端初始化成功")
        except Exception as e:
            logger.warning("Anthropic LLM 初始化失败: %s，回退到规则引擎", e)
            _llm_client = False
    return _llm_client if _llm_client is not False else None


def _get_semantic_cache():
    global _semantic_cache
    if _semantic_cache is not None:
        return _semantic_cache if _semantic_cache is not False else None
    with _init_lock:
        if _semantic_cache is not None:  # double-check
            return _semantic_cache if _semantic_cache is not False else None
        try:
            from src.core.semantic_cache import SemanticCache
            cache_path = os.path.join(_data_dir(), "semantic_cache.json")
            _semantic_cache = SemanticCache(persist_path=cache_path)
            logger.info("语义缓存初始化成功")
        except Exception as e:
            logger.warning("语义缓存初始化失败: %s", e)
            _semantic_cache = False
    return _semantic_cache if _semantic_cache is not False else None


def _get_prompt_engine():
    global _prompt_engine
    if _prompt_engine is not None:
        return _prompt_engine if _prompt_engine is not False else None
    with _init_lock:
        if _prompt_engine is not None:  # double-check
            return _prompt_engine if _prompt_engine is not False else None
        try:
            from src.core.prompt_engine import PromptEngine
            _prompt_engine = PromptEngine()
            logger.info("提示词引擎初始化成功")
        except Exception as e:
            logger.warning("提示词引擎初始化失败: %s", e)
            _prompt_engine = False
    return _prompt_engine if _prompt_engine is not False else None


def _get_learning_loop():
    global _learning_loop
    if _learning_loop is not None:
        return _learning_loop if _learning_loop is not False else None
    with _init_lock:
        if _learning_loop is not None:  # double-check
            return _learning_loop if _learning_loop is not False else None
        try:
            from src.core.learning_loop import LearningLoop
            _learning_loop = LearningLoop()
            logger.info("学习闭环初始化成功")
        except Exception as e:
            logger.warning("学习闭环初始化失败: %s", e)
            _learning_loop = False
    return _learning_loop if _learning_loop is not False else None


def _get_meta_cognition():
    global _meta_cognition
    if _meta_cognition is not None:
        return _meta_cognition if _meta_cognition is not False else None
    with _init_lock:
        if _meta_cognition is not None:  # double-check
            return _meta_cognition if _meta_cognition is not False else None
        try:
            from src.core.meta_cognition import MetaCognition
            _meta_cognition = MetaCognition()
            logger.info("元认知引擎初始化成功")
        except Exception as e:
            logger.warning("元认知引擎初始化失败: %s", e)
            _meta_cognition = False
    return _meta_cognition if _meta_cognition is not False else None


def _get_user_model():
    global _user_model
    if _user_model is not None:
        return _user_model if _user_model is not False else None
    with _init_lock:
        if _user_model is not None:  # double-check
            return _user_model if _user_model is not False else None
        try:
            from src.core.user_model import UserModel
            data_dir = _data_dir()
            os.makedirs(data_dir, exist_ok=True)
            persist_path = os.path.join(data_dir, "user_model.json")
            _user_model = UserModel(persist_path=persist_path)
            logger.info("用户模型初始化成功")
        except Exception as e:
            logger.warning("用户模型初始化失败: %s", e)
            _user_model = False
    return _user_model if _user_model is not False else None


def _get_self_model():
    global _self_model
    if _self_model is not None:
        return _self_model if _self_model is not False else None
    with _init_lock:
        if _self_model is not None:  # double-check
            return _self_model if _self_model is not False else None
        try:
            from src.core.self_model import SelfModel
            data_dir = _data_dir()
            os.makedirs(data_dir, exist_ok=True)
            persist_path = os.path.join(data_dir, "self_model.json")
            _self_model = SelfModel.load(persist_path)
            logger.info("自我模型初始化成功")
        except Exception as e:
            logger.warning("自我模型初始化失败: %s", e)
            _self_model = False
    return _self_model if _self_model is not False else None


def _get_need_engine():
    global _need_engine
    if _need_engine is not None:
        return _need_engine if _need_engine is not False else None
    with _init_lock:
        if _need_engine is not None:  # double-check
            return _need_engine if _need_engine is not False else None
        try:
            from src.core.need_engine import NeedEngine
            _need_engine = NeedEngine()
            logger.info("需求引擎初始化成功")
        except Exception as e:
            logger.warning("需求引擎初始化失败: %s", e)
            _need_engine = False
    return _need_engine if _need_engine is not False else None


def _get_memory_stream():
    global _memory_stream
    if _memory_stream is not None:
        return _memory_stream if _memory_stream is not False else None
    with _init_lock:
        if _memory_stream is not None:  # double-check
            return _memory_stream if _memory_stream is not False else None
        try:
            from src.core.memory_stream import MemoryStream
            _memory_stream = MemoryStream()
            # 注入记忆引擎
            mem = _get_memory_engine()
            if mem:
                _memory_stream.set_memory_engine(mem)
            logger.info("联想记忆流初始化成功")
        except Exception as e:
            logger.warning("联想记忆流初始化失败: %s", e)
            _memory_stream = False
    return _memory_stream if _memory_stream is not False else None


def _get_emotion_engine():
    global _emotion_engine
    if _emotion_engine is not None:
        return _emotion_engine if _emotion_engine is not False else None
    with _init_lock:
        if _emotion_engine is not None:  # double-check
            return _emotion_engine if _emotion_engine is not False else None
        try:
            from src.core.emotion_state import EmotionEngine
            _emotion_engine = EmotionEngine()
            logger.info("情绪引擎初始化成功")
        except Exception as e:
            logger.warning("情绪引擎初始化失败: %s", e)
            _emotion_engine = False
    return _emotion_engine if _emotion_engine is not False else None


def _get_emotion_perception():
    """情绪感知（P2-4）：文本语气 → 六维情绪，纯词典法零依赖、热路径不走 LLM"""
    global _emotion_perception
    if _emotion_perception is not None:
        return _emotion_perception if _emotion_perception is not False else None
    with _init_lock:
        if _emotion_perception is not None:  # double-check
            return _emotion_perception if _emotion_perception is not False else None
        try:
            from src.core.emotion_perception import EmotionPerception
            _emotion_perception = EmotionPerception()
            logger.info("情绪感知初始化成功")
        except Exception as e:
            logger.warning("情绪感知初始化失败: %s", e)
            _emotion_perception = False
    return _emotion_perception if _emotion_perception is not False else None


def _get_living_graph():
    global _living_graph
    if _living_graph is not None:
        return _living_graph if _living_graph is not False else None
    with _init_lock:
        if _living_graph is not None:  # double-check
            return _living_graph if _living_graph is not False else None
        try:
            from src.core.living_graph import LivingGraph
            data_dir = _data_dir()
            os.makedirs(data_dir, exist_ok=True)
            persist_path = os.path.join(data_dir, "living_graph.json")
            _living_graph = LivingGraph(persist_path=persist_path)
            logger.info("活体知识图谱初始化成功")
        except Exception as e:
            logger.warning("活体知识图谱初始化失败: %s", e)
            _living_graph = False
    return _living_graph if _living_graph is not False else None


def _get_inner_loop():
    global _inner_loop
    if _inner_loop is not None:
        return _inner_loop if _inner_loop is not False else None
    with _init_lock:
        if _inner_loop is not None:  # double-check
            return _inner_loop if _inner_loop is not False else None
        try:
            from src.core.inner_loop import InnerLoop
            _inner_loop = InnerLoop()
            logger.info("内心循环初始化成功")
        except Exception as e:
            logger.warning("内心循环初始化失败: %s", e)
            _inner_loop = False
    return _inner_loop if _inner_loop is not False else None


def _get_conversation_state():
    global _conversation_state
    if _conversation_state is not None:
        return _conversation_state if _conversation_state is not False else None
    with _init_lock:
        if _conversation_state is not None:  # double-check
            return _conversation_state if _conversation_state is not False else None
        try:
            from src.core.conversation_state import ConversationState
            _conversation_state = ConversationState()
            logger.info("对话状态初始化成功")
        except Exception as e:
            logger.warning("对话状态初始化失败: %s", e)
            _conversation_state = False
    return _conversation_state if _conversation_state is not False else None


def _get_cog_rec():
    global _cog_rec
    if _cog_rec is not None:
        return _cog_rec if _cog_rec is not False else None
    with _init_lock:
        if _cog_rec is not None:
            return _cog_rec if _cog_rec is not False else None
        try:
            from src.core.cog_rec import CogRecEngine
            data_dir = _data_dir()
            os.makedirs(data_dir, exist_ok=True)
            _cog_rec = CogRecEngine(persist_path=os.path.join(data_dir, "cogrec_rules.json"))
            logger.info("CogRec 引擎初始化成功")
        except Exception as e:
            logger.warning("CogRec 引擎初始化失败: %s", e)
            _cog_rec = False
    return _cog_rec if _cog_rec is not False else None


def _get_action_memory():
    global _action_memory
    if _action_memory is not None:
        return _action_memory if _action_memory is not False else None
    with _init_lock:
        if _action_memory is not None:
            return _action_memory if _action_memory is not False else None
        try:
            from src.core.action_memory import ActionMemory
            data_dir = _data_dir()
            os.makedirs(data_dir, exist_ok=True)
            _action_memory = ActionMemory(persist_path=os.path.join(data_dir, "action_memory.json"))
            logger.info("动作记忆初始化成功")
        except Exception as e:
            logger.warning("动作记忆初始化失败: %s", e)
            _action_memory = False
    return _action_memory if _action_memory is not False else None


def _get_prompt_evolution():
    global _prompt_evolution
    if _prompt_evolution is not None:
        return _prompt_evolution if _prompt_evolution is not False else None
    with _init_lock:
        if _prompt_evolution is not None:
            return _prompt_evolution if _prompt_evolution is not False else None
        try:
            from src.core.prompt_evolution import PromptEvolution
            data_dir = _data_dir()
            os.makedirs(data_dir, exist_ok=True)
            _prompt_evolution = PromptEvolution(persist_path=os.path.join(data_dir, "prompt_evolution.json"))
            logger.info("提示词进化引擎初始化成功")
        except Exception as e:
            logger.warning("提示词进化引擎初始化失败: %s", e)
            _prompt_evolution = False
    return _prompt_evolution if _prompt_evolution is not False else None


def _get_safety_governance():
    global _safety_governance
    if _safety_governance is not None:
        return _safety_governance if _safety_governance is not False else None
    with _init_lock:
        if _safety_governance is not None:
            return _safety_governance if _safety_governance is not False else None
        try:
            from src.core.safety_governance import SafetyGovernance
            _safety_governance = SafetyGovernance()
            logger.info("安全治理层初始化成功")
        except Exception as e:
            logger.warning("安全治理层初始化失败: %s", e)
            _safety_governance = False
    return _safety_governance if _safety_governance is not False else None


def _get_world_model():
    global _world_model
    if _world_model is not None:
        return _world_model if _world_model is not False else None
    with _init_lock:
        if _world_model is not None:  # double-check
            return _world_model if _world_model is not False else None
        try:
            from src.core.world_model import WorldModel
            _world_model = WorldModel()
            logger.info("世界模型初始化成功")
        except Exception as e:
            logger.warning("世界模型初始化失败: %s", e)
            _world_model = False
    return _world_model if _world_model is not False else None


def _get_proactive_engine():
    global _proactive_engine
    if _proactive_engine is not None:
        return _proactive_engine if _proactive_engine is not False else None
    with _init_lock:
        if _proactive_engine is not None:  # double-check
            return _proactive_engine if _proactive_engine is not False else None
        try:
            from src.core.proactive_engine import ProactiveEngine
            _proactive_engine = ProactiveEngine()
            logger.info("主动智能引擎初始化成功")
        except Exception as e:
            logger.warning("主动智能引擎初始化失败: %s", e)
            _proactive_engine = False
    return _proactive_engine if _proactive_engine is not False else None


def _get_sleep_consolidation():
    global _sleep_consolidation
    if _sleep_consolidation is not None:
        return _sleep_consolidation if _sleep_consolidation is not False else None
    with _init_lock:
        if _sleep_consolidation is not None:  # double-check
            return _sleep_consolidation if _sleep_consolidation is not False else None
        try:
            from src.core.sleep_consolidation import SleepConsolidation
            mem = _get_memory_engine()
            persistence = getattr(mem, "persistence", None) if mem else None
            _sleep_consolidation = SleepConsolidation(
                memory_engine=mem,
                persistence_manager=persistence,
                llm_client=_get_llm_client(),
            )
            logger.info("睡眠整合引擎初始化成功")
        except Exception as e:
            logger.warning("睡眠整合引擎初始化失败: %s", e)
            _sleep_consolidation = False
    return _sleep_consolidation if _sleep_consolidation is not False else None


def _get_policy_model():
    """基底神经节（策略模型管理器）—— 快速反射通道，RAK_REFLEX=1 才启用"""
    global _policy_model
    if _policy_model is not None:
        return _policy_model if _policy_model is not False else None
    with _init_lock:
        if _policy_model is not None:
            return _policy_model if _policy_model is not False else None
        try:
            from src.core.policy_model import PolicyModelManager, action_space_from_capabilities
            _policy_model = PolicyModelManager()
            _policy_model.get_or_create("default",
                                        action_space_from_capabilities())
            logger.info("策略模型（基底神经节）初始化成功")
        except Exception as e:
            logger.warning("策略模型初始化失败: %s", e)
            _policy_model = False
    return _policy_model if _policy_model is not False else None


def _get_agentic_rag():
    """Agentic RAG 多跳检索引擎（检索函数接记忆引擎）"""
    global _agentic_rag
    if _agentic_rag is not None:
        return _agentic_rag if _agentic_rag is not False else None
    with _init_lock:
        if _agentic_rag is not None:
            return _agentic_rag if _agentic_rag is not False else None
        try:
            from src.core.agentic_rag import AgenticRAGWithLLM, RetrievalResult

            def _retrieve(query, top_k=5):
                mem = _get_memory_engine()
                if mem is None:
                    return []
                results = mem.recall(query, top_k=top_k)
                return [
                    RetrievalResult(content=r.entry.content, source="memory",
                                    similarity=r.similarity)
                    for r in results
                ]

            _agentic_rag = AgenticRAGWithLLM(
                retrieve_fn=_retrieve, llm_client=_get_llm_client()
            )
            logger.info("Agentic RAG 初始化成功")
        except Exception as e:
            logger.warning("Agentic RAG 初始化失败: %s", e)
            _agentic_rag = False
    return _agentic_rag if _agentic_rag is not False else None


def _get_super_memory():
    """超长期记忆（幂等 + FTS5 + 记忆图）—— 只读引用，惰性初始化，失败不阻断"""
    global _super_memory
    if _super_memory is not None:
        return _super_memory if _super_memory is not False else None
    with _init_lock:
        if _super_memory is not None:
            return _super_memory if _super_memory is not False else None
        try:
            from src.core.memory_longterm import get_super_memory
            _super_memory = get_super_memory()
            logger.info("超长期记忆已接线")
        except Exception as e:
            logger.warning("超长期记忆初始化失败: %s", e)
            _super_memory = False
    return _super_memory if _super_memory is not False else None


def _get_memory_graph():
    """记忆即图（多跳扩散召回 + 路径发现）—— 构建在超长期记忆之上"""
    global _memory_graph
    if _memory_graph is not None:
        return _memory_graph if _memory_graph is not False else None
    with _init_lock:
        if _memory_graph is not None:
            return _memory_graph if _memory_graph is not False else None
        try:
            from src.core.memory_graph import get_memory_graph
            _memory_graph = get_memory_graph()
            logger.info("记忆图谱已接线")
        except Exception as e:
            logger.warning("记忆图谱初始化失败: %s", e)
            _memory_graph = False
    return _memory_graph if _memory_graph is not False else None


def _wire_cognitive_graph():
    """
    统一认知图：把真实依赖注入 InnerLoop / ProactiveEngine / MemoryStream。

    这些模块原来各自带空依赖实例（runtime_server 与 decision_engine 各建一套，
    导致有依赖的没被启动、被启动的没依赖）。这里以 decision_engine 单例为唯一
    事实源，一次接线，消除双实例。
    """
    inner = _get_inner_loop()
    if inner:
        inner.set_dependencies(
            emotion_engine=_get_emotion_engine(),
            need_engine=_get_need_engine(),
            living_graph=_get_living_graph(),
            self_model=_get_self_model(),
            world_model=_get_world_model(),
            conversation_state=_get_conversation_state(),
        )

    proactive = _get_proactive_engine()
    if proactive:
        proactive.set_dependencies(
            world_model=_get_world_model(),
            user_model=_get_user_model(),
            learning_loop=_get_learning_loop(),
        )

    stream = _get_memory_stream()
    if stream:
        stream.set_memory_engine(_get_memory_engine())


# ========== LLM 调用（StreamMA 流式优化） ==========

def _try_parse_json(text: str) -> Optional[dict]:
    """
    尝试从文本中解析 JSON。

    StreamMA 核心思想：头部步骤质量高，一旦检测到完整 JSON 立即返回，
    不等待 LLM stream 结束。这将延迟从"完整响应时间"缩短到"JSON 出现时间"。
    """
    if not text or "{" not in text:
        return None
    text = text.strip()
    # 剥离 markdown 代码块
    if text.startswith("```"):
        parts = text.split("```")
        if len(parts) >= 3:
            text = parts[1]
            if text.startswith("json"):
                text = text[4:]
        text = text.strip()
    # 快速检查：必须有 { 和 } 才可能是完整 JSON
    if "}" not in text:
        return None
    try:
        start = text.find("{")
        end = text.rfind("}") + 1
        return json.loads(text[start:end])
    except (json.JSONDecodeError, ValueError):
        return None


def _llm_decide(system_prompt: str, user_message: str,
                max_retries: int = 3) -> Optional[dict]:
    """
    调用 LLM 进行决策（流式提前返回 + 指数退避重试）。

    StreamMA 优化：使用 streaming API，逐 chunk 累积文本，
    一旦检测到完整 JSON 立即返回，不等待 stream 结束。

    重试策略：不降级，排队重试。指数退避 1s/2s/4s。
    """
    client = _get_llm_client()
    if client is None:
        return None

    model = get_model()

    for attempt in range(max_retries + 1):
        result = [None]
        exception = [None]
        cancelled = threading.Event()

        def _stream_call():
            try:
                with client.messages.stream(
                    model=model,
                    max_tokens=256,
                    system=system_prompt,
                    messages=[{"role": "user", "content": user_message}],
                    extra_body=thinking_extra(),
                ) as stream:
                    accumulated = ""
                    for text_chunk in stream.text_stream:
                        if cancelled.is_set():
                            return
                        accumulated += text_chunk
                        parsed = _try_parse_json(accumulated)
                        if parsed is not None:
                            result[0] = parsed
                            return
                    parsed = _try_parse_json(accumulated)
                    if parsed is not None:
                        result[0] = parsed
            except Exception as e:
                if not cancelled.is_set():
                    exception[0] = e

        thread = threading.Thread(target=_stream_call, daemon=True)
        thread.start()
        thread.join(timeout=15.0)

        if thread.is_alive():
            cancelled.set()
            if attempt < max_retries:
                wait = 2 ** attempt
                logger.warning("LLM 流式调用超时（尝试 %d/%d），%ds 后重试",
                               attempt + 1, max_retries + 1, wait)
                time.sleep(wait)
                continue
            else:
                logger.error("LLM 流式调用超时（%d 次尝试全部失败）", max_retries + 1)
                return None

        if exception[0]:
            if attempt < max_retries:
                wait = 2 ** attempt
                logger.warning("LLM 决策失败（尝试 %d/%d）: %s，%ds 后重试",
                               attempt + 1, max_retries + 1, exception[0], wait)
                time.sleep(wait)
                continue
            else:
                logger.error("LLM 决策失败（%d 次尝试全部失败）: %s", max_retries + 1, exception[0])
                return None

        # 成功
        if attempt > 0:
            logger.info("LLM 决策成功（第 %d 次尝试）", attempt + 1)
        return result[0]

    return None


def _llm_decompose(system_prompt: str, user_message: str,
                   max_retries: int = 3) -> Optional[List[dict]]:
    """
    调用 LLM 进行多动作分解（流式提前返回 + 指数退避重试）。

    StreamMA 优化：与 _llm_decide 相同的流式策略。
    重试策略：不降级，排队重试。指数退避 1s/2s/4s。
    """
    client = _get_llm_client()
    if client is None:
        return None

    model = get_model()

    for attempt in range(max_retries + 1):
        result = [None]
        exception = [None]
        cancelled = threading.Event()

        def _stream_call():
            try:
                with client.messages.stream(
                    model=model,
                    max_tokens=1024,
                    system=system_prompt,
                    messages=[{"role": "user", "content": user_message}],
                    extra_body=thinking_extra(),
                ) as stream:
                    accumulated = ""
                    for text_chunk in stream.text_stream:
                        if cancelled.is_set():
                            return
                        accumulated += text_chunk
                        parsed = _try_parse_json(accumulated)
                        if parsed is not None:
                            actions = parsed.get("actions", [])
                            if actions:
                                result[0] = actions
                                return
                    parsed = _try_parse_json(accumulated)
                    if parsed is not None:
                        result[0] = parsed.get("actions", [])
            except Exception as e:
                if not cancelled.is_set():
                    exception[0] = e

        thread = threading.Thread(target=_stream_call, daemon=True)
        thread.start()
        thread.join(timeout=20.0)

        if thread.is_alive():
            cancelled.set()
            if attempt < max_retries:
                wait = 2 ** attempt
                logger.warning("LLM 分解超时（尝试 %d/%d），%ds 后重试",
                               attempt + 1, max_retries + 1, wait)
                time.sleep(wait)
                continue
            else:
                logger.error("LLM 分解超时（%d 次尝试全部失败）", max_retries + 1)
                return None

        if exception[0]:
            if attempt < max_retries:
                wait = 2 ** attempt
                logger.warning("LLM 分解失败（尝试 %d/%d）: %s，%ds 后重试",
                               attempt + 1, max_retries + 1, exception[0], wait)
                time.sleep(wait)
                continue
            else:
                logger.error("LLM 分解失败（%d 次尝试全部失败）: %s", max_retries + 1, exception[0])
                return None

        if attempt > 0:
            logger.info("LLM 分解成功（第 %d 次尝试）", attempt + 1)
        return result[0]

    return None


# ========== 决策引擎 ==========

class DecisionEngine:
    """
    决策引擎 — 大脑前额叶皮层。

    四层决策（元认知增强）：
    1. 语义缓存（<1ms）：高频查询直接返回
    2. 元认知评估：置信度打分 + 策略选择
    3. LLM 深思（~1s）：注入记忆 + 用户画像 + 学习洞察
    4. 规则引擎兜底

    关键改进：不确定时主动询问，而非硬答。
    """

    def __init__(self):
        _get_llm_client()
        _get_memory_engine()
        _get_semantic_cache()
        _get_prompt_engine()
        _get_learning_loop()
        _get_meta_cognition()
        _get_user_model()
        _get_self_model()
        _get_need_engine()
        _get_memory_stream()
        _get_emotion_engine()
        _get_living_graph()
        _get_world_model()
        _get_proactive_engine()

        # 统一认知图（注入依赖，消除双实例）
        _wire_cognitive_graph()

        # 启动联想记忆流
        stream = _get_memory_stream()
        if stream:
            stream.start()

    def decide(self, request, force_llm: bool = False) -> dict:
        """
        核心决策逻辑 — 元认知增强版。

        流程：
        1. 语义缓存 → 命中则直接返回
        2. 元认知评估置信度 → 不确定则主动询问
        3. 用户纠正历史检查 → 避免重复犯错
        4. LLM 深思（注入记忆+画像+洞察）→ 返回
        5. 规则引擎兜底
        """
        trace_id = request.trace_id
        start_time = time.time()
        logger.info("[TraceID: %s] 决策引擎启动...", trace_id)

        # 输入校验
        validation = self._validate_request(request)
        if not validation["is_valid"]:
            return {
                "status": "error",
                "error_code": "INVALID_REQUEST",
                "error_message": validation["message"],
            }

        available_actions = list(request.available_actions)
        query = request.state or request.action or ""

        # ── 步骤 0: 复合指令检测 ──
        # "A 和 B"、"先 A 再 B"、"A，然后 B" → 走多动作分解路径
        if query and self._is_compound_command(query):
            logger.info("[TraceID: %s] 检测到复合指令，走多动作分解", trace_id)
            return self.decide_from_text(
                text=query,
                available_actions=available_actions,
                trace_id=trace_id,
                device_state=request.state or "",
            )

        # ── 步骤 0.5: 记录对话状态 ──
        conv = _get_conversation_state()
        if conv and query:
            conv.add_user_message(query)

        # ── 步骤 1: 语义缓存（<1ms）──────────────────────
        cache = _get_semantic_cache()
        cache_hit = False
        cache_similarity = 0.0

        # force_llm 模式：跳过所有缓存，直接走 LLM
        if force_llm:
            logger.info("[TraceID: %s] force_llm 模式，跳过缓存", trace_id)
        elif cache and query:
            cached = cache.lookup(query, available_actions)
            if cached:
                cache_hit = True
                cache_similarity = cached.get("_similarity", 0.0)
                # 改写命中：Dice 层已校验（阈值 + 意图类别守卫），视为语义确认，
                # 直接走快通道返回——否则会被元认知低置信度丢回 LLM，快通道失效。
                cache_is_paraphrase = "_para_similarity" in cached
                logger.info("[TraceID: %s] 语义缓存命中: %s%s", trace_id, cached['action'],
                            "（改写层确认）" if cache_is_paraphrase else "")

                # 元认知评估：缓存命中但也要检查置信度
                meta = _get_meta_cognition()
                if meta:
                    assessment = meta.evaluate_confidence(
                        query=query,
                        cache_hit=True,
                        cache_similarity=cache_similarity,
                        cache_is_paraphrase=cache_is_paraphrase,
                    )
                    if assessment.should_confirm and not cache_is_paraphrase:
                        # 缓存命中但置信度低（可能是语义匹配但不精确）——仅对非改写
                        # 的弱余弦命中才继续深思；改写命中已过守卫，直接采用。
                        logger.info("[TraceID: %s] 缓存命中但置信度低 (%s)，继续深思", trace_id, assessment.score)
                    else:
                        # 高置信度缓存命中（含改写层确认的命中）
                        result = {"status": "ok", **cached}
                        self._record_to_user_model(query, cached.get("action", ""), trace_id)
                        self._record_feedback(trace_id, query, result, True)
                        latency = int((time.time() - start_time) * 1000)
                        self._record_meta_decision(query, "cache", assessment.score, latency)
                        return result
                else:
                    # 无元认知，直接返回缓存
                    result = {"status": "ok", **cached}
                    self._record_to_user_model(query, cached.get("action", ""), trace_id)
                    self._record_feedback(trace_id, query, result, True)
                    return result

        # ── 步骤 1.5: CogRec 规则匹配 + ActionMemory 重放 ──
        # CogRec: LLM 教的规则，<1ms 命中
        cog_rec = _get_cog_rec()
        if not force_llm and cog_rec and query:
            rule_result = cog_rec.match(query, available_actions)
            if rule_result:
                result = {"status": "ok", **rule_result}
                self._record_to_user_model(query, rule_result["action"], trace_id)
                self._record_feedback(trace_id, query, result, True)
                latency = int((time.time() - start_time) * 1000)
                logger.info("[TraceID: %s] CogRec 规则命中: %s (%sms)",
                            trace_id, rule_result["action"], latency)
                return result

        # ActionMemory: 完整轨迹重放，<1ms 命中
        action_mem = _get_action_memory()
        if not force_llm and action_mem and query:
            replay_result = action_mem.replay(query, available_actions)
            if replay_result:
                result = {"status": "ok", **replay_result}
                self._record_to_user_model(query, replay_result["action"], trace_id)
                self._record_feedback(trace_id, query, result, True)
                latency = int((time.time() - start_time) * 1000)
                logger.info("[TraceID: %s] ActionMemory 重放: %s (%sms)",
                            trace_id, replay_result["action"], latency)
                return result

        # 反射弧：基底神经节（RAK_REFLEX=1 且已训练才启用）
        reflex = self._reflex_path(query, available_actions)
        if reflex:
            result = {"status": "ok", **reflex}
            self._record_to_user_model(query, reflex["action"], trace_id)
            self._record_feedback(trace_id, query, result, True)
            latency = int((time.time() - start_time) * 1000)
            logger.info("[TraceID: %s] 反射弧命中: %s (%sms)",
                        trace_id, reflex["action"], latency)
            return result

        # ── 步骤 2: 用户纠正历史检查 ─────────────────────
        user_model = _get_user_model()
        correction_hint = ""
        has_correction_history = False
        if user_model and query:
            correction_hint = user_model.get_correction_context(query) or ""
            has_correction_history = bool(correction_hint)
            if correction_hint:
                logger.info("[TraceID: %s] 发现纠正历史: %s", trace_id, correction_hint)

        # ── 步骤 3: 意图推断（用户画像）──────────────────
        user_profile_summary = ""
        if user_model:
            user_profile_summary = user_model.get_profile_summary()

        # ── 步骤 3.5: 自我认知 + 情绪 + 需求 ────────────
        self_model = _get_self_model()
        emotion = _get_emotion_engine()
        need_engine = _get_need_engine()

        self_context = ""
        if self_model:
            self_model.update_task(query[:50])
            self_context += f"\n\n## 自我认知\n{self_model.who_am_i()}"

        if emotion:
            emotion.on_new_interaction()
            # 文本语气情绪感知（P2-4）：从用户措辞推断情绪并融入六维状态，
            # 在读取情绪描述前执行，使本次 prompt 能反映刚感知到的情绪
            perception = _get_emotion_perception()
            if perception:
                perception.apply_to(emotion, query)
            emotion_state = emotion.state.to_dict()
            emotion_desc = emotion.state.describe()
            if emotion_desc:
                self_context += f"\n\n## 当前情绪\n{emotion_desc}（stress={emotion_state['stress']:.2f}, confidence={emotion_state['confidence']:.2f}）"

        if need_engine:
            needs = need_engine.update()
            need_desc = needs.describe()
            if need_desc:
                self_context += f"\n\n## 内部需求\n{need_desc}"

        # 联想记忆流的洞察
        stream = _get_memory_stream()
        if stream:
            insight = stream.get_unused_insight()
            if insight:
                self_context += f"\n\n## 联想洞察\n{insight.content}"

        # 内心独白（Agent 的持续思考）
        inner = _get_inner_loop()
        if inner:
            narrative = inner.get_narrative()
            if narrative and "刚醒来" not in narrative:
                self_context += f"\n\n{narrative}"

        # 对话状态 + 发散思考上下文（无缝衔接的关键）
        conv = _get_conversation_state()
        if conv:
            conv_context = conv.get_context_for_response()
            if conv_context:
                self_context += f"\n\n{conv_context}"

        # ── 步骤 4: 记忆检索 ─────────────────────────────
        memory_context = self._build_memory_context(query)

        # PromptEvolution: 注入进化后的指南
        prompt_evo = _get_prompt_evolution()
        if prompt_evo and query:
            guidelines = prompt_evo.get_relevant(query, max_items=3)
            if guidelines:
                guidelines_text = "\n".join(f"- {g}" for g in guidelines)
                memory_context += f"\n\n## 学习到的指南\n{guidelines_text}"

        # ── 步骤 5: 构建提示词（记忆 + 用户画像 + 自我 + 情绪 + 纠正）──
        prompt_engine = _get_prompt_engine()
        # state 字段被重载：go-kernel 传设备状态 JSON；CLI/A2A/benchmark 传用户
        # 自然语言指令。只有真实设备状态才渲染进"当前设备状态"，否则模型会把
        # 用户指令误读成设备状态报告。
        device_state = request.state if self._looks_like_device_state(request.state) else ""
        if prompt_engine:
            extra_context = ""
            if user_profile_summary:
                extra_context += f"\n\n## 用户画像\n{user_profile_summary}"
            if correction_hint:
                extra_context += f"\n\n## ⚠️ 纠正提醒\n{correction_hint}"
            if self_context:
                extra_context += self_context

            system_prompt = prompt_engine.build_system_prompt(
                available_actions=available_actions,
                memory_context=memory_context + extra_context,
                device_state=device_state,
            )
        else:
            system_prompt = self._build_fallback_prompt(available_actions)
            if correction_hint:
                system_prompt += f"\n\n{correction_hint}"
            if self_context:
                system_prompt += self_context

        # ── 步骤 6: 构建用户消息 ─────────────────────────
        if request.action:
            user_msg = f"执行动作: {request.action}, 参数: {request.params_json or '{}'}"
        else:
            # state 是用户自然语言指令（CLI/A2A/benchmark 均如此传）——
            # 必须明示是"用户说"，否则模型会把指令误读成设备状态报告
            user_msg = f"用户说: {request.state or '（无输入）'}"

        # ── 步骤 7: 深思（agent 内核，降级单发 JSON） ─────
        llm_result = self._agent_decide(query, available_actions, system_prompt,
                                        user_msg, trace_id)

        # ── 步骤 8: 元认知置信度评估 ─────────────────────
        meta = _get_meta_cognition()
        if meta:
            assessment = meta.evaluate_confidence(
                query=query,
                cache_hit=cache_hit,
                cache_similarity=cache_similarity,
                memory_match_count=memory_context.count("\n") if memory_context else 0,
                llm_response=llm_result,
                rule_match=False,
                user_expertise=user_model.profile.expertise_level if user_model else 0.5,
                has_correction_history=has_correction_history,
            )

            strategy_decision = meta.select_strategy(
                query=query,
                confidence=assessment,
                cache_hit=cache_hit,
                available_actions=available_actions,
                user_expertise=user_model.profile.expertise_level if user_model else 0.5,
            )

            logger.info("[TraceID: %s] 元认知: 置信度=%.2f (%s), 策略=%s",
                        trace_id, assessment.score, assessment.level, strategy_decision.strategy)

            # 确认逻辑：仅在 LLM 未返回有效结果 + 策略明确要求时才确认
            llm_has_valid_result = llm_result is not None and llm_result.get("action")
            if (assessment.should_confirm
                    and strategy_decision.strategy == "ask_user"
                    and not llm_has_valid_result):
                latency = int((time.time() - start_time) * 1000)
                self._record_meta_decision(query, "ask_user", assessment.score, latency)
                return {
                    "status": "confirm",
                    "message": assessment.confirmation_prompt,
                    "confidence": assessment.score,
                    "reasoning": assessment.reasoning,
                    "suggested_action": "",
                }

        # ── 步骤 9: 处理 LLM 结果 ───────────────────────
        if llm_result is not None:
            chosen = llm_result.get("action", "")
            if chosen not in available_actions:
                logger.warning("LLM 选择了不可用动作 '%s'，回退到第一个", chosen)
                chosen = available_actions[0] if available_actions else ""

            result = {
                "status": "ok",
                "action": chosen,
                "params_json": llm_result.get("params_json", "{}"),
            }

            # LLM 的自然语言回复（问答、聊天等）
            answer = llm_result.get("answer", "")
            if answer:
                result["answer"] = answer
            elif chosen == "idle" and query:
                # idle 不能沉默——必须回复用户
                result["answer"] = self._generate_idle_response(query, memory_context)

            # 透传 agent 内核的工具轨迹（供 benchmark 度量工具效率 / 诊断）
            if llm_result.get("trace"):
                result["trace"] = llm_result["trace"]
            if llm_result.get("session_id"):
                result["session_id"] = llm_result["session_id"]

            # 注入置信度提示
            if meta:
                hint = meta.format_confidence_hint(assessment)
                if hint:
                    result["confidence_hint"] = hint

            # 安全治理检查
            safety = _get_safety_governance()
            if safety:
                allowed, reason = safety.check(chosen, query)
                if not allowed:
                    logger.warning("[TraceID: %s] 安全治理阻止: %s → %s", trace_id, chosen, reason)
                    result["status"] = "blocked"
                    result["error_code"] = "SAFETY_VIOLATION"
                    result["error_message"] = reason
                    return result
                safety.record_action(chosen)

            # 收集认知架构中间状态（五层认知架构展示）
            cognitive = {}
            if emotion:
                es = emotion.state.to_dict()
                cognitive["emotion"] = {
                    "joy": round(es.get("joy", 0), 2),
                    "trust": round(es.get("trust", 0), 2),
                    "stress": round(es.get("stress", 0), 2),
                    "confidence": round(es.get("confidence", 0), 2),
                }
            if meta and assessment:
                cognitive["meta_cognition"] = {
                    "confidence": round(assessment.score if hasattr(assessment, 'score') else 0, 2),
                    "strategy": assessment.strategy if hasattr(assessment, 'strategy') else "unknown",
                }
            if need_engine:
                needs = need_engine.update()
                cognitive["needs"] = {"desc": needs.describe()[:50] if needs.describe() else ""}
            if cognitive:
                result["cognitive_state"] = cognitive

            # 存入语义缓存（防污染：动作指令却回 idle 的失败决策不缓存）
            if cache and query:
                if chosen == "idle" and self._is_action_command(query):
                    logger.info("[Cache] 动作指令回 idle，跳过缓存（防污染）: %s", query[:30])
                else:
                    cache.store(query, result, available_actions)

            # 决策质量门：动作指令却回 idle = 失败决策（LLM 误判），
            # 不学习规则/不缓存/不记成功 —— 否则一次误判会被 CogRec/ActionMemory
            # 固化成规则，永久污染快速通道。
            decision_ok = not (chosen == "idle" and self._is_action_command(query))
            if not decision_ok:
                logger.info("[Decision] 动作指令回 idle（%s），视为失败，跳过学习/缓存",
                            query[:30])

            # 记录到记忆 + 学习闭环 + 用户模型
            self._store_decision_memory(trace_id, request, result, memory_context)
            self._record_feedback(trace_id, query, result, decision_ok)
            self._record_to_user_model(query, chosen, trace_id)

            # 记录到新模块（成功/失败按真实质量）
            self._record_to_new_modules(query, chosen, decision_ok)

            # CogRec / ActionMemory / PromptEvolution：仅有效决策才学习
            if cog_rec and query and chosen and decision_ok:
                cog_rec.learn_from_success(query, chosen, llm_result.get("params_json", "{}"),
                                          answer=llm_result.get("answer", ""))

            if action_mem and query and chosen and decision_ok:
                action_mem.record(
                    query=query, action=chosen,
                    params_json=llm_result.get("params_json", "{}"),
                    context={"device_id": request.state},
                    result=result,
                )

            if prompt_evo and query:
                if decision_ok:
                    prompt_evo.on_success(query)
                else:
                    prompt_evo.on_failure(query)

            # 记录助手回复到对话状态
            self._record_assistant_response(conv, chosen)

            latency = int((time.time() - start_time) * 1000)
            if meta:
                self._record_meta_decision(query, "llm", assessment.score, latency)

            logger.info("[TraceID: %s] LLM 决策完成: %s (%sms)", trace_id, chosen, latency)
            return result

        # ── 步骤 10: 规则引擎兜底 ────────────────────────
        logger.info("[TraceID: %s] LLM 不可用，使用规则引擎", trace_id)
        if request.action:
            decision = self._handle_action_confirmation(request)
        else:
            decision = self._handle_state_to_action(request)

        self._store_decision_memory(trace_id, request, decision, memory_context)
        self._record_to_user_model(query, decision.get("action", ""), trace_id)
        self._record_to_new_modules(query, decision.get("action", ""), decision.get("status") == "ok")
        self._record_assistant_response(conv, decision.get("action", ""))

        latency = int((time.time() - start_time) * 1000)
        if meta:
            self._record_meta_decision(query, "rule", 0.5, latency)

        logger.info("[TraceID: %s] 规则引擎决策完成: %s (%sms)", trace_id, decision.get('action'), latency)
        return decision

    def decide_from_text(self, text: str, available_actions: List[str],
                         trace_id: str = "", device_state: str = "") -> dict:
        """
        文本 → 多原子动作分解（元认知增强版）。
        """
        logger.info("[TraceID: %s] 文本决策引擎启动: '%s'", trace_id, text)

        # 语义缓存
        cache = _get_semantic_cache()
        if cache:
            cached = cache.lookup(text, available_actions)
            if cached:
                logger.info("[TraceID: %s] 语义缓存命中", trace_id)
                self._record_to_user_model(text, cached.get("action", ""), trace_id)
                return {"status": "ok", **cached}

        # 用户纠正历史
        user_model = _get_user_model()
        correction_hint = ""
        if user_model:
            correction_hint = user_model.get_correction_context(text) or ""

        # 记忆 + 用户画像
        memory_context = self._build_memory_context(text)
        if user_model:
            profile = user_model.get_profile_summary()
            if profile:
                memory_context += f"\n\n## 用户画像\n{profile}"
        if correction_hint:
            memory_context += f"\n\n## ⚠️ 纠正提醒\n{correction_hint}"

        # 构建提示词
        prompt_engine = _get_prompt_engine()
        if prompt_engine:
            system_prompt = prompt_engine.build_decompose_prompt(
                available_actions=available_actions,
                memory_context=memory_context,
                device_state=device_state,
            )
        else:
            system_prompt = self._build_fallback_decompose_prompt(available_actions)
            if correction_hint:
                system_prompt += f"\n\n{correction_hint}"

        # LLM 分解
        actions = _llm_decompose(system_prompt, f"用户指令: {text}")

        if actions is not None:
            valid = [a for a in actions if a.get("action") in available_actions]
            if valid:
                logger.info("[TraceID: %s] LLM 分解完成: %s 个动作", trace_id, len(valid))
                self._store_text_decision_memory(trace_id, text, valid, True, memory_context)
                self._record_to_user_model(text, valid[0].get("action", ""), trace_id)
                result = {"status": "ok", "asr_text": text, "actions": valid,
                          "action": self._primary_action(valid, available_actions)}
                self._store_text_cache(text, result, available_actions)
                return result

        # 规则兜底
        logger.info("[TraceID: %s] LLM 不可用，规则引擎兜底", trace_id)
        rule_actions = self._rule_decompose(text, available_actions)
        self._store_text_decision_memory(trace_id, text, rule_actions, False, memory_context)
        if rule_actions:
            self._record_to_user_model(text, rule_actions[0].get("action", ""), trace_id)

        result = {"status": "ok", "asr_text": text, "actions": rule_actions,
                  "action": self._primary_action(rule_actions, available_actions)}
        self._store_text_cache(text, result, available_actions)
        return result

    # ========== Agentic 深思（LangGraph 工具调用内核） ==========

    def _primary_action(self, actions: list, available_actions: list) -> str:
        """从分解动作列表中取『主动作』（第一个合法动作），用于补齐顶层 action 契约。

        多动作路径（decide_from_text）历史只返回 actions 列表、无顶层 action，
        导致下游 res.get("action") 为空（baseline 记为 '?'）、语义缓存落不实动作、
        paraphrase 无法复用。这里取首个合法动作为顶层 action，保证与单动作路径
        返回契约一致；无合法动作时安全降级 idle（若可用）。
        """
        for a in actions or []:
            act = (a or {}).get("action", "")
            if act in available_actions:
                return act
        return "idle" if "idle" in available_actions else (available_actions[0] if available_actions else "")

    def _store_text_cache(self, text: str, result: dict, available_actions: list):
        """把多动作/复合决策的顶层 action 落入语义缓存（修复复合路径的学习链盲区）。

        历史：decide_from_text 只 lookup 不 store，复合 cold 决策永不缓存，
        paraphrase 无法复用（baseline 3/6/9 未命中根因）。这里复用 decide() 的
        防污染守门：动作指令若回 idle（顶层无实动作）则不缓存。
        """
        cache = _get_semantic_cache()
        if not cache or not text:
            return
        chosen = result.get("action", "")
        if chosen == "idle" and self._is_action_command(text):
            logger.info("[Cache] 多动作决策回 idle，跳过缓存（防污染）: %s", text[:30])
            return
        if not chosen:
            return
        try:
            cache.store(text, result, available_actions)
        except Exception as e:
            logger.warning("[Cache] 多动作决策缓存失败: %s", e)

    def _agent_decide(self, query: str, available_actions: list,
                      system_prompt: str, user_msg: str,
                      trace_id: str = "") -> Optional[dict]:
        """
        深思步骤：优先 LangGraph agent 内核（RAK_AGENT=1，默认开），
        失败/模型不支持工具调用时降级为单发 JSON 决策。
        """
        if os.getenv("RAK_AGENT", "1") == "0":
            return _llm_decide(system_prompt, user_msg)
        result = None
        try:
            from src.core.agent_loop import run_agent
            result = run_agent(user_msg, available_actions,
                               system_prompt=system_prompt, trace_id=trace_id)
        except Exception as e:
            logger.warning("[AgentLoop] 调用失败，降级单发决策: %s", e)
        if result:
            logger.info("[AgentLoop] agent 决策: action=%s, 轨迹=%s",
                        result.get("action"), result.get("trace"))
            return {
                "action": result["action"],
                "params_json": result.get("params_json", "{}"),
                "answer": result.get("answer", ""),
                "trace": result.get("trace", []),
                "session_id": result.get("session_id", ""),
            }
        return _llm_decide(system_prompt, user_msg)

    # ========== 用户模型交互 ==========

    def _record_to_user_model(self, query: str, action: str, trace_id: str = ""):
        """记录交互到用户模型"""
        user_model = _get_user_model()
        if user_model and query:
            try:
                user_model.record_interaction(query=query, action=action)
            except Exception as e:
                logger.warning("[UserModel] 记录失败: %s", e)

    def _record_assistant_response(self, conv, action: str):
        """记录助手回复到对话状态"""
        if conv and action:
            try:
                conv.add_assistant_message(f"执行: {action}")
            except Exception as e:
                logger.warning("[ConversationState] 记录失败: %s", e)

    def record_user_correction(self, original_query: str, wrong_action: str,
                               correct_action: str):
        """外部接口：记录用户纠正"""
        user_model = _get_user_model()
        if user_model:
            user_model.record_correction(original_query, wrong_action, correct_action)
            logger.info("用户纠正已记录: '%s' → %s", original_query, correct_action)

        # 通知学习闭环（Reflexion 即时反思）
        loop = _get_learning_loop()
        if loop:
            loop.on_correction(original_query, wrong_action, correct_action)

        # 元认知校准：纠正 = 明确的决策错误信号（此前 record_outcome 从未被调用）
        meta = _get_meta_cognition()
        if meta:
            meta.record_outcome(original_query, was_correct=False, feedback="correction")

        # CogRec: 从纠正中学习（最高优先级规则）
        cog_rec = _get_cog_rec()
        if cog_rec:
            cog_rec.learn_from_correction(original_query, wrong_action, correct_action)

        # PromptEvolution: 添加战术指南（短期纠错）
        prompt_evo = _get_prompt_evolution()
        if prompt_evo:
            prompt_evo.add_tactical(
                f"用户纠正: '{original_query}' 应该执行 {correct_action}，不是 {wrong_action}",
                confidence=0.95,
                source="correction",
                ttl_hits=15,
            )

        # 更新信任度
        self_model = _get_self_model()
        if self_model:
            self_model.update_relationship("default_user", trust_delta=-0.05)

        # 超长期记忆：纠正是最强的终身学习信号（幂等）
        super_mem = _get_super_memory()
        if super_mem:
            try:
                mem_id = super_mem.remember(
                    content=f"纠正: '{original_query}' 应执行 {correct_action}，不是 {wrong_action}",
                    memory_type="procedural", scope="default",
                    importance=0.95,
                    metadata={"type": "correction", "wrong": wrong_action,
                              "correct": correct_action},
                )
                self._index_memory_graph(
                    mem_id,
                    f"纠正: '{original_query}' 应执行 {correct_action}，不是 {wrong_action}",
                    scope="default",
                )
            except Exception as e:
                logger.warning("[SuperMemory] 纠正记忆失败: %s", e)

        # 内心循环（事件驱动 — 会自动更新情绪和需求）
        inner = _get_inner_loop()
        if inner:
            inner.on_event("correction", {
                "original_query": original_query,
                "wrong_action": wrong_action,
                "correct_action": correct_action,
            })

    def record_user_feedback(self, query: str, feedback: str):
        """外部接口：记录用户反馈"""
        user_model = _get_user_model()
        if user_model:
            user_model.record_interaction(query=query, action="", feedback=feedback)

        # 元认知校准：显式反馈 = 决策对错信号（空反馈不参与校准）
        if feedback in ("positive", "negative"):
            meta = _get_meta_cognition()
            if meta:
                meta.record_outcome(query, was_correct=(feedback == "positive"),
                                    feedback=feedback)

        # 内心循环（事件驱动）
        inner = _get_inner_loop()
        if inner:
            inner.on_event("feedback", {"query": query, "feedback": feedback})

    def _index_memory_graph(self, mem_id: str, content: str, scope: str = "default"):
        """把超长期记忆注册进记忆图谱（索引节点，供多跳联想召回）"""
        if not mem_id or not content:
            return
        graph = _get_memory_graph()
        if graph is None:
            return
        try:
            graph.index(mem_id, content, scope=scope)
        except Exception as e:
            logger.warning("[MemoryGraph] 节点索引失败: %s", e)

    def _record_to_new_modules(self, query: str, action: str, success: bool):
        """记录决策结果到新模块（事件驱动）"""

        # 活体知识图谱（自动建图）
        graph = _get_living_graph()
        if graph:
            try:
                graph.auto_build_from_interaction(query, action, success)
                if graph._stats["total_auto_builds"] % 20 == 0:
                    graph.save()
            except Exception as e:
                logger.warning("[LivingGraph] 自动建图失败: %s", e)

        # 联想记忆流
        stream = _get_memory_stream()
        if stream:
            stream.inject_memory(f"{query} → {action} ({'成功' if success else '失败'})")

        # 自我模型
        self_model = _get_self_model()
        if self_model:
            self_model.update_focus(query[:30])

        # 内心循环（事件驱动 — 会自动更新情绪和需求）
        inner = _get_inner_loop()
        if inner:
            inner.on_event("decision", {
                "query": query,
                "action": action,
                "success": success,
            })

    # ========== 基底神经节（策略模型反射弧） ==========

    def _build_state_features(self, query: str) -> dict:
        """把查询转为策略模型的数值特征（关键词 + 长度）"""
        features = {"query_len": min(1.0, len(query) / 20.0)}
        for kw in ["开", "关", "前进", "后退", "左转", "右转", "锁", "门",
                   "灯", "挥手", "点头", "摇头", "跳舞", "停止", "打开", "关闭"]:
            features[f"kw_{kw}"] = 1.0 if kw in query else 0.0
        return features

    def _reflex_path(self, query: str, available_actions: list) -> Optional[dict]:
        """
        基底神经节反射弧：已训练的模式直接反应，<1ms 绕过 LLM。

        仅在 RAK_REFLEX=1 且模型见过足够样本（total_updates >= 20）
        且置信度 >= 0.85 且非探索（method=policy）时才触发。
        """
        if os.getenv("RAK_REFLEX", "0") != "1":
            return None
        pm = _get_policy_model()
        if pm is None:
            return None
        try:
            model = pm.get_or_create("default")
            if model.total_updates < 20:
                return None  # 随机权重不可作反射
            from src.core.policy_model import StateVector
            decision = model.decide(
                StateVector(features=self._build_state_features(query))
            )
            if decision.method != "policy" or decision.confidence < 0.85:
                return None
            if decision.action_name not in available_actions:
                return None
            return {"action": decision.action_name, "params_json": "{}",
                    "source": "reflex"}
        except Exception as e:
            logger.debug("[Reflex] 反射失败: %s", e)
            return None

    def _update_policy_model(self, query: str, action: str, reward: float):
        """策略模型在线学习（REINFORCE 风格）：成功 +1，失败 -1"""
        if os.getenv("RAK_REFLEX", "0") != "1":
            return
        pm = _get_policy_model()
        if pm is None or not action:
            return
        try:
            model = pm.get_or_create("default")
            action_id = model.action_space.get_id(action)
            if action_id < 0:
                return
            from src.core.policy_model import StateVector
            model.update(
                StateVector(features=self._build_state_features(query)),
                action_id, reward,
            )
        except Exception as e:
            logger.debug("[Reflex] 学习失败: %s", e)

    # ========== 元认知交互 ==========

    def _record_meta_decision(self, query: str, strategy: str,
                              confidence: float, latency_ms: int):
        """记录决策到元认知"""
        meta = _get_meta_cognition()
        if meta:
            try:
                meta.record_decision(query, strategy, confidence, latency_ms)
            except Exception as e:
                logger.warning("[MetaCognition] 记录失败: %s", e)

    def get_confidence_assessment(self, query: str, available_actions: list) -> dict:
        """外部接口：获取置信度评估（不执行决策）"""
        meta = _get_meta_cognition()
        if not meta:
            return {"status": "unavailable"}

        cache = _get_semantic_cache()
        cache_hit = False
        cache_sim = 0.0
        if cache:
            cached = cache.lookup(query, available_actions)
            if cached:
                cache_hit = True
                cache_sim = cached.get("_similarity", 0.98)

        assessment = meta.evaluate_confidence(
            query=query,
            cache_hit=cache_hit,
            cache_similarity=cache_sim,
        )
        return {
            "status": "ok",
            "level": assessment.level,
            "score": assessment.score,
            "reasoning": assessment.reasoning,
            "should_confirm": assessment.should_confirm,
        }

    # ========== 记忆上下文构建 ==========

    def _is_knowledge_question(self, text: str) -> bool:
        """判断是否为知识性问题（非直接动作指令）"""
        question_markers = ["什么", "怎么", "为什么", "如何", "吗", "?", "？",
                            "几点", "是谁", "哪个", "哪一"]
        action_markers = ["开", "关", "前进", "后退", "转", "停止",
                          "挥手", "点头", "摇头", "跳舞", "锁门"]
        has_question = any(m in text for m in question_markers)
        has_action = any(m in text for m in action_markers)
        return has_question and not has_action

    def _build_memory_context(self, query: str) -> str:
        """
        构建记忆上下文 — 双通道：扩散激活 + 传统检索。

        优先使用 LivingGraph 扩散激活（联想式记忆），
        同时保留传统 TopK 检索作为补充（精确记忆）。
        """
        if not query:
            return ""

        parts = []

        # ── 通道 1: 活体图谱扩散激活 ──
        graph = _get_living_graph()
        if graph:
            activations = graph.diffuse_from_text(query, energy=1.0, max_depth=3)
            if activations:
                graph_context = graph.to_memory_context(activations, max_items=8)
                parts.append(graph_context)
                logger.info("[LivingGraph] 扩散激活 %d 个节点", len(activations))

        # ── 通道 2: 传统记忆检索（补充精确匹配）──
        memory = _get_memory_engine()
        if memory:
            # 语义记忆（事实、偏好、个人信息）
            semantic = memory.recall(query, top_k=5, memory_types=["semantic"])
            if semantic:
                parts.append("## 已知事实和用户偏好")
                for r in semantic:
                    parts.append(f"- {r.entry.content}")

            # 程序性记忆（纠正、操作经验）
            procedural = memory.recall(query, top_k=3, memory_types=["procedural"])
            if procedural:
                parts.append("## 相关经验（含纠正记录）")
                for r in procedural:
                    parts.append(f"- {r.entry.content}")

            # 情景记忆（最近发生的事件）
            episodic = memory.recall(query, top_k=3, memory_types=["episodic"])
            if episodic:
                parts.append("## 近期事件")
                for r in episodic:
                    parts.append(f"- {r.entry.content}")

            context = memory.get_context(max_tokens=300)
            if context:
                parts.append(f"## 当前对话\n{context}")

        # ── 通道 3: 超长期记忆（渐进披露 L1：只注入紧凑索引）──
        super_mem = _get_super_memory()
        if super_mem:
            try:
                scope = "default"
                sm_hits = super_mem.recall(query, scope=scope, top_k=4)
                if sm_hits:
                    sm_lines = []
                    for h in sm_hits:
                        sm_lines.append(
                            f"- [{h.memory_type}] ({h.importance:.1f}) {h.content}"
                        )
                    parts.append("## 超长期记忆（跨会话）\n" + "\n".join(sm_lines))
                    logger.info("[SuperMemory] 注入 %d 条跨会话记忆", len(sm_hits))
            except Exception as e:
                logger.warning("[SuperMemory] 检索失败: %s", e)

        # ── 通道 4: 记忆即图（多跳扩散召回，带联想路径）──
        graph = _get_memory_graph()
        if graph:
            try:
                g_hits = graph.query(query, scope="default", top_k=3, hops=2)
                if g_hits:
                    g_lines = []
                    for g in g_hits:
                        if len(g.path) > 1:
                            g_lines.append(f"- [{g.memory_type}] {g.content}（联想: {'→'.join(g.path)}）")
                        else:
                            g_lines.append(f"- [{g.memory_type}] {g.content}")
                    parts.append("## 记忆图谱联想\n" + "\n".join(g_lines))
                    logger.info("[MemoryGraph] 注入 %d 条图谱联想", len(g_hits))
            except Exception as e:
                logger.warning("[MemoryGraph] 检索失败: %s", e)

        # ── 通道 5: 已学会技能（Voyager 沉淀，跨会话恢复）──
        loop = _get_learning_loop()
        if loop:
            try:
                digest = loop.get_skills_digest()
                if digest:
                    parts.append(digest)
            except Exception as e:
                logger.warning("[Skills] 技能注入失败: %s", e)

        # Agentic RAG 多跳检索：知识问题 + 记忆稀疏 + RAK_AGENTIC_RAG=1
        if (os.getenv("RAK_AGENTIC_RAG", "0") == "1"
                and self._is_knowledge_question(query)
                and sum(len(p) for p in parts) < 150):
            rag = _get_agentic_rag()
            if rag:
                try:
                    rag_result = rag.query(query, top_k=4)
                    if rag_result.answer:
                        parts.append("## 多跳检索证据")
                        for ev in rag_result.evidence[:5]:
                            parts.append(f"- {ev[:120]}")
                        logger.info("[AgenticRAG] 多跳检索 %d 步，注入证据",
                                    rag_result.total_steps)
                except Exception as e:
                    logger.warning("[AgenticRAG] 查询失败: %s", e)

        result = "\n".join(parts)
        if result:
            logger.info("[Memory] 注入记忆上下文到 prompt")
        # 上下文压缩（G2）：记忆上下文超预算时结构化压缩，防上下文腐烂
        budget = int(os.getenv("RAK_MEMORY_BUDGET", "3000"))
        if len(result) > budget:
            try:
                from src.core.compaction import compact_context
                compacted = compact_context(result, max_chars=budget)
                if compacted:
                    result = compacted
            except Exception as e:
                logger.warning("[Memory] 上下文压缩失败（保持原文）: %s", e)
        return result

    # ========== 学习闭环 ==========

    def _record_feedback(self, trace_id: str, query: str, result: dict, success: bool):
        loop = _get_learning_loop()
        if loop:
            try:
                loop.on_decision(trace_id, query, result, success)
            except Exception as e:
                logger.warning("[Learning] 反馈记录失败: %s", e)
        # 策略模型在线学习（反射弧的数据来源）
        try:
            self._update_policy_model(query, result.get("action", ""),
                                      1.0 if success else -1.0)
        except Exception as e:
            logger.debug("[Reflex] 学习反馈失败: %s", e)

    # ========== 记忆存储 ==========

    def _store_decision_memory(self, trace_id: str, request, result: dict,
                                memory_context: str = ""):
        memory = _get_memory_engine()
        if memory is None:
            return

        try:
            action = result.get("action", "unknown")
            success = result.get("status") == "ok"

            content = f"决策: action={action}, state={request.state or 'N/A'}"
            if memory_context:
                content += f", 参考记忆: {memory_context[:100]}"

            memory.remember(
                content=content,
                memory_type="episodic",
                importance=_emotional_importance(
                    SUCCESS_MEMORY_IMPORTANCE if success else FAILURE_MEMORY_IMPORTANCE),
                metadata={"trace_id": trace_id, "action": action, "success": success},
            )

            memory.record_execution(
                trace_id=trace_id, action=action, success=success,
                context=request.state or "", result=result.get("status", ""),
            )

            # 同步写超长期记忆（幂等：同状态决策不重复落盘）+ 记忆图索引
            super_mem = _get_super_memory()
            if super_mem:
                try:
                    mem_id = super_mem.remember(
                        content=content, memory_type="episodic", scope="default",
                        importance=_emotional_importance(
                    SUCCESS_MEMORY_IMPORTANCE if success else FAILURE_MEMORY_IMPORTANCE),
                        metadata={"trace_id": trace_id, "action": action, "success": success},
                    )
                    self._index_memory_graph(mem_id, content, scope="default")
                except Exception as e:
                    logger.warning("[SuperMemory] 存储失败: %s", e)
        except Exception as e:
            logger.warning("[Memory] 存储决策记忆失败: %s", e)

    def _store_text_decision_memory(self, trace_id: str, text: str,
                                     actions: List[dict], llm_used: bool,
                                     memory_context: str = ""):
        memory = _get_memory_engine()
        if memory is None:
            return

        try:
            action_names = [a.get("action", "?") for a in actions]
            content = f"语音指令: '{text}' → 动作: {', '.join(action_names)}"
            content += " (LLM)" if llm_used else " (规则)"

            memory.remember(
                content=content,
                memory_type="episodic",
                importance=_emotional_importance(TEXT_DECISION_IMPORTANCE),
                metadata={"trace_id": trace_id, "asr_text": text,
                          "actions": action_names, "llm_used": llm_used},
            )

            super_mem = _get_super_memory()
            if super_mem:
                try:
                    mem_id = super_mem.remember(
                        content=content, memory_type="episodic", scope="default",
                        importance=_emotional_importance(TEXT_DECISION_IMPORTANCE),
                        metadata={"trace_id": trace_id, "asr_text": text,
                                  "actions": action_names, "llm_used": llm_used},
                    )
                    self._index_memory_graph(mem_id, content, scope="default")
                except Exception as e:
                    logger.warning("[SuperMemory] 存储文本记忆失败: %s", e)
        except Exception as e:
            logger.warning("[Memory] 存储文本记忆失败: %s", e)

    # ========== 规则引擎兜底 ==========

    def _generate_idle_response(self, query: str, memory_context: str = "") -> str:
        """
        生成 idle 时的默认回复。

        不能沉默——用户说了话，Agent 必须回应。
        用 LLM 生成自然的回复，失败时用模板。
        """
        llm = _get_llm_client()
        if llm:
            try:
                prompt = f"""用户说: "{query}"

{f"已知信息:{chr(10)}{memory_context[:500]}" if memory_context else ""}

用户在和你聊天或问问题，但你没有对应的设备动作可以执行。
请用自然的中文回复用户（简短，1-2句话）。
不要说"我无法执行"，而是像朋友一样回应。"""

                response = llm.messages.create(
                    model=get_model(),
                    max_tokens=128,
                    system="你是 Rak，一个温暖的智能家居助手。用自然的中文简短回复。",
                    messages=[{"role": "user", "content": prompt}],
                    extra_body=thinking_extra(),
                )
                for block in response.content:
                    if hasattr(block, "text"):
                        return block.text.strip()
            except Exception as e:
                logger.warning("[Decision] idle 回复生成失败: %s", e)

        # 模板降级
        return "收到！有什么需要帮忙的随时说～"

    def _looks_like_device_state(self, text: str) -> bool:
        """state 是否为真实设备状态（go-kernel JSON），而非用户自然语言指令"""
        if not text or not text.strip():
            return False
        stripped = text.strip()
        if not (stripped.startswith("{") or stripped.startswith("[")):
            return False
        try:
            data = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            return False
        if isinstance(data, dict):
            # 设备状态关键字段
            if any(k in data for k in ("device_id", "online", "status",
                                       "capabilities", "sensors", "position")):
                return True
        return False

    def _is_action_command(self, text: str) -> bool:
        """是否为动作指令（而非闲聊/提问）：含动作动词或设备名词。
        用于缓存防污染 —— 动作指令却回 idle 是失败决策，不缓存。"""
        markers = [
            "开", "关", "打开", "关闭", "锁", "门", "灯", "前进", "后退",
            "左转", "右转", "挥手", "招手", "点头", "摇头", "跳舞", "停",
            "走", "转", "把", "来", "去",
        ]
        return any(m in text for m in markers)

    _COMPOUND_VERB_STEMS = ["开", "关", "挥", "招", "点", "摇", "跳", "走", "转",
                            "停", "前进", "后退", "锁", "舞", "来", "去"]

    def _is_compound_command(self, text: str) -> bool:
        """
        检测是否为复合指令。

        复合模式：
        - "A 和 B"、"A 并 B"、"A 且 B"
        - "先 A 再 B"、"A 以后 B"
        - "A，然后 B"、"A，再 B"
        - "A，B"（逗号分隔的多个动作）
        - 两个及以上动作动词词干（如"挥手并点头""跳完舞以后把灯关掉"）
        """
        def _has_action(side: str) -> bool:
            return any(v in side for v in self._COMPOUND_VERB_STEMS)

        compound_markers = [
            " 和 ", " 与 ", "及", "以及",
            "并", "并且", "跟", "且",
            "先", "然后", "再", "接着", "以后",
            "同时", "顺便", "还有",
        ]

        # 检查是否有复合标记（且两侧都含动作动词，排除"我们以后再聊"这类闲聊）
        for marker in compound_markers:
            if marker in text:
                parts = text.split(marker)
                if len(parts) >= 2 and _has_action(parts[0]) and _has_action(parts[1]):
                    return True

        # 逗号分隔的多个动作指令
        if "，" in text:
            parts = text.split("，")
            if len(parts) >= 2:
                action_count = sum(1 for p in parts if _has_action(p))
                if action_count >= 2:
                    return True

        # 动作动词词干计数：>=2 个不同动词 = 复合指令
        found = {v for v in self._COMPOUND_VERB_STEMS if v in text}
        if len(found) >= 2:
            return True

        return False

    def _rule_decompose(self, text: str, available_actions: List[str]) -> List[dict]:
        keyword_map = {
            "开门": "lock_open", "开锁": "lock_open", "打开门": "lock_open",
            "把门打开": "lock_open", "打开锁": "lock_open",
            "关门": "lock_close", "锁门": "lock_close", "关上门": "lock_close",
            "把门锁上": "lock_close", "锁上": "lock_close",
            "开灯": "light_on", "打开灯": "light_on", "把灯打开": "light_on",
            "开一下灯": "light_on", "灯打开": "light_on",
            "关灯": "light_off", "把灯关上": "light_off", "关一下灯": "light_off",
            "把灯关掉": "light_off", "灯关掉": "light_off", "关掉灯": "light_off",
            "跳舞": "dance", "跳个舞": "dance", "舞": "dance",
            "前进": "move_forward", "往前走": "move_forward", "向前": "move_forward",
            "后退": "move_back", "往后走": "move_back", "向后": "move_back",
            "左转": "turn_left", "向左转": "turn_left",
            "右转": "turn_right", "向右转": "turn_right",
            "挥手": "wave_hand", "招手": "wave_hand",
            "摇头": "shake_head", "点头": "nod",
            "跳舞": "dance",
            "停止": "emergency_stop", "停": "emergency_stop",
            "open": "lock_open", "unlock": "lock_open",
            "close": "lock_close", "lock": "lock_close",
            "forward": "move_forward", "back": "move_back",
            "left": "turn_left", "right": "turn_right",
            "wave": "wave_hand", "nod": "nod", "shake": "shake_head",
            "dance": "dance", "stop": "emergency_stop",
        }

        sorted_kw = sorted(keyword_map.keys(), key=len, reverse=True)
        actions = []
        remaining = text

        for kw in sorted_kw:
            if kw in remaining:
                action_name = keyword_map[kw]
                if action_name in available_actions:
                    actions.append({
                        "action": action_name,
                        "params_json": "{}",
                        "priority": 1,
                    })
                    remaining = remaining.replace(kw, "", 1)

        if not actions and available_actions:
            # 无可匹配关键词：宁可选 idle（安全无操作），不选任意首动作
            chosen = "idle" if "idle" in available_actions else available_actions[0]
            actions.append({
                "action": chosen,
                "params_json": "{}",
                "priority": 2,
            })

        return actions

    def _validate_request(self, request) -> dict:
        if not request.available_actions:
            return {"is_valid": False, "message": "available_actions 不能为空"}

        if request.action and request.action not in request.available_actions:
            return {
                "is_valid": False,
                "message": f"动作 '{request.action}' 不在允许列表中",
            }

        # 没有 action、没有 state、没有音频 → 无任何可决策的输入
        if not (request.action or request.state or getattr(request, "audio", None)):
            return {"is_valid": False, "message": "action 与 state 不能同时为空"}

        if request.params_json:
            try:
                json.loads(request.params_json)
            except json.JSONDecodeError:
                return {"is_valid": False, "message": "params_json 不是有效的 JSON"}

        return {"is_valid": True}

    def _handle_action_confirmation(self, request) -> dict:
        return {
            "status": "ok",
            "action": request.action,
            "params_json": request.params_json,
        }

    def _handle_state_to_action(self, request) -> dict:
        if not request.available_actions:
            return {
                "status": "error",
                "error_code": "NO_AVAILABLE_ACTIONS",
                "error_message": "无可用动作",
            }

        chosen = request.available_actions[0]
        default_params = {}
        if chosen == "move_forward":
            default_params = {"distance_cm": 5, "speed": 50}
        elif chosen == "turn_left":
            default_params = {"angle_deg": 90, "speed": 30}

        return {
            "status": "ok",
            "action": chosen,
            "params_json": json.dumps(default_params, ensure_ascii=False),
        }

    def _build_fallback_prompt(self, available_actions: List[str]) -> str:
        actions_desc = "\n".join(f"- {a}" for a in available_actions)
        return f"""你是一个嵌入式设备决策引擎。从可用动作中选择最合适的。

## 可用动作
{actions_desc}

## 输出格式
返回 JSON: {{"action": "动作名", "params_json": "{{}}", "reasoning": "理由"}}"""

    def _build_fallback_decompose_prompt(self, available_actions: List[str]) -> str:
        actions_desc = "\n".join(f"- {a}" for a in available_actions)
        return f"""将用户指令分解为原子动作序列。

## 可用原子动作
{actions_desc}

## 输出格式
返回 JSON: {{"actions": [{{"action": "动作名", "params_json": "{{}}", "priority": 0}}]}}"""

    # ========== 统计接口 ==========

    def get_memory_stats(self) -> dict:
        memory = _get_memory_engine()
        if memory is None:
            return {"status": "unavailable"}
        return memory.stats()

    def get_user_model_stats(self) -> dict:
        user_model = _get_user_model()
        if user_model is None:
            return {"status": "unavailable"}
        return user_model.get_stats()

    def get_meta_cognition_stats(self) -> dict:
        meta = _get_meta_cognition()
        if meta is None:
            return {"status": "unavailable"}
        return meta.get_stats()

    def reflect(self) -> dict:
        """触发元认知自我反思"""
        meta = _get_meta_cognition()
        if meta is None:
            return {"status": "unavailable"}
        return meta.reflect()

    def get_self_model_stats(self) -> dict:
        self_model = _get_self_model()
        if self_model is None:
            return {"status": "unavailable"}
        return self_model.get_stats()

    def get_need_engine_stats(self) -> dict:
        need = _get_need_engine()
        if need is None:
            return {"status": "unavailable"}
        return need.get_stats()

    def get_memory_stream_stats(self) -> dict:
        stream = _get_memory_stream()
        if stream is None:
            return {"status": "unavailable"}
        return stream.get_stats()

    def get_emotion_stats(self) -> dict:
        emotion = _get_emotion_engine()
        if emotion is None:
            return {"status": "unavailable"}
        return emotion.get_stats()

    def get_who_am_i(self) -> str:
        """自我介绍"""
        self_model = _get_self_model()
        if self_model is None:
            return "自我模型未初始化"
        return self_model.who_am_i()

    def get_need_suggestion(self) -> Optional[dict]:
        """获取需求引擎的行为建议"""
        need = _get_need_engine()
        if need is None:
            return None
        need.update()
        return need.suggest_action()

    def get_living_graph_stats(self) -> dict:
        graph = _get_living_graph()
        if graph is None:
            return {"status": "unavailable"}
        return graph.get_stats()

    def diffuse_memory(self, query: str) -> list[dict]:
        """外部接口：从查询扩散激活记忆"""
        graph = _get_living_graph()
        if graph is None:
            return []
        results = graph.diffuse_from_text(query)
        return [
            {"label": r.label, "energy": r.energy, "depth": r.depth, "path": r.path}
            for r in results[:10]
        ]

    def save_living_graph(self):
        """外部接口：保存活体图谱"""
        graph = _get_living_graph()
        if graph:
            graph.save()

    def get_inner_loop_stats(self) -> dict:
        inner = _get_inner_loop()
        if inner is None:
            return {"status": "unavailable"}
        return inner.get_stats()

    def get_narrative(self) -> str:
        """获取内心独白"""
        inner = _get_inner_loop()
        if inner is None:
            return ""
        return inner.get_narrative()

    def get_conversation_stats(self) -> dict:
        conv = _get_conversation_state()
        if conv is None:
            return {"status": "unavailable"}
        return conv.get_stats()

    def get_wandering_context(self) -> str:
        """获取发散思考上下文"""
        conv = _get_conversation_state()
        if conv is None:
            return ""
        return conv.get_wandering_context()
