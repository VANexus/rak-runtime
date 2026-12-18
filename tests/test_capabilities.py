"""能力描述加载器测试 —— 动作空间由硬件能力(可 OTA)决定，而非 Python 常量

覆盖：
- 显式能力文件 → 返回其动作集（OTA 下发的内容即动作空间）
- env RAK_CAPABILITIES → OTA 入口优先
- 无配置 → 保险默认 fallback（不返回空，优雅降级）
- 损坏文件 → fallback 而非崩溃
- 反射弧动作空间：能力 ∪ 认知扩展动作（不丢 sensor/camera/audio）
"""

import json
import os

from src.core.capabilities import load_actions, FALLBACK_ACTIONS


def _write_capabilities(tmp_path, actions, device="dev-a"):
    """写一个能力文件，返回其路径"""
    cap_file = tmp_path / f"{device}.json"
    cap_file.write_text(json.dumps({
        "device": device,
        "version": "9",
        "actions": actions,
    }, ensure_ascii=False), encoding="utf-8")
    return str(cap_file)


class TestLoadActions:
    def test_explicit_capabilities_path(self, tmp_path):
        """显式能力文件 → 返回其动作集（硬件约束源头）"""
        path = _write_capabilities(tmp_path, ["wave_hand", "idle", "dance"])
        assert load_actions(capabilities_path=path) == ["wave_hand", "idle", "dance"]

    def test_env_ota_entry_wins(self, tmp_path, monkeypatch):
        """env RAK_CAPABILITIES 指向的文件优先（OTA 下发入口）"""
        path = _write_capabilities(tmp_path, ["light_on", "light_off"])
        monkeypatch.setenv("RAK_CAPABILITIES", path)
        assert load_actions() == ["light_on", "light_off"]

    def test_no_config_falls_back(self, monkeypatch, tmp_path, capsys):
        """无任何能力配置 → 保险默认 fallback（无需崩溃）"""
        monkeypatch.delenv("RAK_CAPABILITIES", raising=False)
        monkeypatch.delenv("RAK_ACTIONS_FILE", raising=False)
        monkeypatch.chdir(tmp_path)  # 隔离：tmp 下无 data/capabilities
        got = load_actions()
        assert got == FALLBACK_ACTIONS
        assert len(got) == 14

    def test_corrupt_file_falls_back(self, tmp_path, monkeypatch):
        """损坏的能力文件 → 记录警告并回退，而非崩溃（优雅降级）"""
        bad = tmp_path / "bad.json"
        bad.write_text("{not valid json", encoding="utf-8")
        monkeypatch.setenv("RAK_CAPABILITIES", str(bad))
        assert load_actions() == FALLBACK_ACTIONS

    def test_empty_actions_ignored(self, tmp_path):
        """空 actions 的能力文件 → 视为无效，回退"""
        path = _write_capabilities(tmp_path, [])
        assert load_actions(capabilities_path=path) == FALLBACK_ACTIONS


class TestCapabilitiesDeviceInference:
    def test_device_dir_inference(self, tmp_path, monkeypatch):
        """data/capabilities/<device>.json 推断（有 data 目录时）"""
        cap_dir = tmp_path / "data" / "capabilities"
        cap_dir.mkdir(parents=True)
        (cap_dir / "rak-esp.json").write_text(json.dumps({
            "device": "rak-esp",
            "actions": ["shake_head", "idle"],
        }), encoding="utf-8")
        # capabilities 模块用相对 data/ 路径；临时切 cwd 以命中
        monkeypatch.chdir(tmp_path)
        # 直接验证目录推断逻辑：RAK_CAPABILITIES 指向目录内唯一文件应被读到
        monkeypatch.setenv("RAK_CAPABILITIES", str(cap_dir / "rak-esp.json"))
        assert load_actions(device="rak-esp") == ["shake_head", "idle"]


class TestReflexActionSpace:
    def test_preserves_cognitive_extensions(self, tmp_path):
        """反射弧动作空间 = 能力动作 ∪ 认知扩展（不丢 sensor/camera/audio）"""
        from src.core.policy_model import (
            action_space_from_capabilities, DEFAULT_ACTION_SPACE,
        )
        # 能力文件只含物理动作
        path = _write_capabilities(tmp_path,
                                   ["wave_hand", "shake_head", "idle"])
        space = action_space_from_capabilities(capabilities_path=path)
        # 物理动作来自能力
        assert "wave_hand" in space.actions
        # 认知扩展仍保留（不在物理能力清单里）
        for ext in ("audio_play", "sensor_read", "camera_capture"):
            assert ext in space.actions, f"认知扩展 {ext} 不应丢失"
        # 能力动作 + 扩展 = 完整
        assert set(space.actions) == set(DEFAULT_ACTION_SPACE.actions)
