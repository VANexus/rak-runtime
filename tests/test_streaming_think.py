"""流式投机思考（StreamingDecider）测试 —— 里程碑 D（StreamMA 系统化）

验证投机执行的核心语义：
- try_extract_json：从流式文本投机提取完整 JSON（含 markdown / 纯 / 不完整）
- valid_action_result：动作合法性校验（内部校验环）
- StreamingDecider：逐 chunk 累积 → 投机命中提前返回；
  非法/不完整中间态 → 继续累积（不提前返回越界动作）
- 命中统计
"""

from src.core.streaming_think import (
    try_extract_json, valid_action_result, StreamingDecider,
)


class TestTryExtractJson:
    def test_plain_json(self):
        assert try_extract_json('{"action": "light_on"}') == {"action": "light_on"}

    def test_incomplete_returns_none(self):
        """不完整 JSON（无闭括号）→ None（继续累积）"""
        assert try_extract_json('{"action": "light_') is None

    def test_markdown_fenced(self):
        """markdown 代码块内 JSON 可提取"""
        txt = '```json\n{"action": "dance"}\n```'
        assert try_extract_json(txt) == {"action": "dance"}

    def test_no_json_returns_none(self):
        assert try_extract_json("只是一段话没有结构") is None


class TestValidActionResult:
    def test_valid_action_true(self):
        assert valid_action_result({"action": "light_on", "params_json": "{}"},
                                   ["light_on", "idle"]) is True

    def test_out_of_actions_false(self):
        """动作不在可用集 → False（防止投机遇界动作）"""
        assert valid_action_result({"action": "explode"}, ["light_on", "idle"]) is False

    def test_missing_action_false(self):
        assert valid_action_result({"reason": "无动作"}, ["light_on"]) is False

    def test_empty_actions_allows_any(self):
        """可用集为空视为不约束"""
        assert valid_action_result({"action": "anything"}, []) is True


class TestStreamingDecider:
    def test_feed_cumulative_hit(self):
        """逐 chunk 累积，完整 JSON 出现时投机命中"""
        d = StreamingDecider(["light_on", "dance"])
        d.begin()
        assert d.feed('{"action": "') is None          # 未完成
        assert d.feed('light_on", "params_json": "{}"}') == {"action": "light_on",
                                                             "params_json": "{}"}

    def test_invalid_mid_state_waits(self):
        """非法动作的中间态不提前返回（校验环：拒采信越界动作）"""
        d = StreamingDecider(["light_on", "dance"])
        d.begin()
        # 越界动作（explode 不在可用集）→ feed 返回 None，不提前返回
        assert d.feed('{"action": "explode"}') is None
        # 后续累积仍以非法动作结尾 → 继续 None
        assert d.feed(' x') is None

    def test_early_hit_and_stats(self):
        """提前返回命中计入统计"""
        d = StreamingDecider(["nod"])
        d.begin()
        d.feed('{"action": "nod"}')
        d.early_hit()
        stats = d.stats()
        assert stats["early_hits"] == 1
        assert stats["total_decisions"] == 1
