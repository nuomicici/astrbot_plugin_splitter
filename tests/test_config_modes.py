import json
import os
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path

from astrbot.api import AstrBotConfig
from splitter.config import (
    CONFIG_PATHS,
    RESET_MODE_DEFAULTS,
    apply_advanced_mode_defaults,
    apply_simple_mode_defaults,
    convert_config_mode,
    get_adv_cfg,
    get_cfg,
    get_simple_cfg,
    migrate_config,
)


def _schema_object_defaults(group_schema):
    def value_for(item):
        if "default" in item:
            return json.loads(json.dumps(item["default"]))
        if item.get("type") == "object":
            return {key: value_for(value) for key, value in item.get("items", {}).items()}
        if item.get("type") == "template_list":
            return []
        return None

    return {key: value_for(item) for key, item in group_schema["items"].items()}


class ConfigModesTests(unittest.TestCase):
    def setUp(self):
        schema_path = os.path.join(os.path.dirname(__file__), "..", "_conf_schema.json")
        with open(schema_path, "r", encoding="utf-8") as f:
            self.schema = json.load(f)

    def test_schema_structure(self):
        """验证 Schema 的顶层键与模式条件绑定"""
        self.assertIn("config_mode", self.schema)
        self.assertEqual(self.schema["config_mode"]["default"], RESET_MODE_DEFAULTS)
        self.assertEqual(
            self.schema["config_mode"]["options"],
            ["简易模式", "进阶模式", "专业模式"],
        )
        self.assertNotIn(RESET_MODE_DEFAULTS, self.schema["config_mode"]["options"])
        self.assertIn("simple_settings", self.schema)
        self.assertIn("adv_basic_settings", self.schema)
        self.assertIn("adv_split_settings", self.schema)
        self.assertIn("adv_clean_settings", self.schema)
        self.assertIn("adv_reply_media_settings", self.schema)
        self.assertIn("adv_delay_settings", self.schema)
        self.assertIn("basic_settings", self.schema)
        self.assertIn("split_settings", self.schema)
        self.assertIn("clean_settings", self.schema)
        self.assertIn("reply_media_settings", self.schema)
        self.assertIn("delay_settings", self.schema)

        # 检查进阶模式的 condition
        adv_groups = [
            "adv_basic_settings", "adv_split_settings", "adv_clean_settings",
            "adv_reply_media_settings", "adv_delay_settings"
        ]
        for grp in adv_groups:
            self.assertEqual(self.schema[grp].get("condition"), {"config_mode": "进阶模式"})

        # 检查补全项
        adv_basic = self.schema["adv_basic_settings"]["items"]
        self.assertIn("max_length_no_split_adv", adv_basic)
        self.assertIn("max_length_to_disable_adv", adv_basic)
        self.assertIn("enable_tts_for_segments_adv", adv_basic)

        adv_split = self.schema["adv_split_settings"]["items"]
        self.assertIn("min_segment_length_adv", adv_split)
        self.assertIn("trim_segment_edge_blank_lines_adv", adv_split)

        adv_reply = self.schema["adv_reply_media_settings"]["items"]
        self.assertIn("enable_reply_adv", adv_reply)
        self.assertIn("enable_smart_reply_adv", adv_reply)
        self.assertIn("at_strategy_adv", adv_reply)
        self.assertIn("face_strategy_adv", adv_reply)
        self.assertIn("other_media_strategy_adv", adv_reply)

        pro_basic = self.schema["basic_settings"]["items"]
        self.assertIn("enable_tts_for_segments", pro_basic)

    def test_simple_mode_defaults(self):
        """测试简易模式默认映射"""
        config = {
            "config_mode": "简易模式",
            "simple_settings": {
                "enable_split": True,
                "max_segments_simple": 5,
                "send_speed": "自然",
                "enable_reply_simple": True,
            }
        }
        overrides = apply_simple_mode_defaults(config)
        self.assertTrue(overrides["enable_group_split"])
        self.assertEqual(overrides["max_segments"], 5)
        self.assertTrue(overrides["enable_reply"])
        self.assertTrue(overrides["enable_tts_for_segments"])

    def test_advanced_mode_modular_reading(self):
        """测试进阶模式模块化分组配置读取与补全项生效"""
        config = {
            "config_mode": "进阶模式",
            "adv_basic_settings": {
                "enable_group_split_adv": True,
                "max_length_no_split_adv": 20,
                "max_length_to_disable_adv": 1000,
                "enable_tts_for_segments_adv": False,
            },
            "adv_split_settings": {
                "split_chars_adv": ["。", "！"],
                "max_segments_adv": 4,
                "min_segment_length_adv": 15,
                "trim_segment_edge_blank_lines_adv": False,
            },
            "adv_clean_settings": {
                "clean_before_items_adv": ["test"],
            },
            "adv_reply_media_settings": {
                "enable_reply_adv": False,
                "enable_smart_reply_adv": True,
                "at_strategy_adv": "单独",
            },
            "adv_delay_settings": {
                "send_speed_adv": "快速",
            }
        }
        overrides = apply_advanced_mode_defaults(config)
        self.assertTrue(overrides["enable_group_split"])
        self.assertEqual(overrides["max_length_no_split"], 20)
        self.assertEqual(overrides["max_length_to_disable"], 1000)
        self.assertFalse(overrides["enable_tts_for_segments"])
        self.assertEqual(overrides["max_segments"], 4)
        self.assertEqual(overrides["min_segment_length"], 15)
        self.assertFalse(overrides["trim_segment_edge_blank_lines"])
        self.assertFalse(overrides["enable_reply"])
        self.assertTrue(overrides["enable_smart_reply"])
        self.assertEqual(overrides["at_strategy"], "单独")
        self.assertEqual(overrides["delay_strategy"], "fixed")
        self.assertEqual(overrides["fixed_delay"], 0.3)

    def test_legacy_advanced_settings_migration(self):
        """测试原有旧版 advanced_settings 字典的平滑迁移与原配置保留"""
        old_config = {
            "config_mode": "进阶模式",
            "advanced_settings": {
                "enable_group_split_adv": False,
                "split_scope_adv": "全部输出",
                "split_chars_adv": ["\n", "；"],
                "clean_before_items_adv": ["冗余文本"],
                "send_speed_adv": "慢速",
            }
        }
        migrate_config(old_config)

        # 检查是否平滑迁移到新分组
        self.assertIn("adv_basic_settings", old_config)
        self.assertFalse(old_config["adv_basic_settings"]["enable_group_split_adv"])
        self.assertEqual(old_config["adv_basic_settings"]["split_scope_adv"], "全部输出")
        self.assertEqual(old_config["adv_split_settings"]["split_chars_adv"], ["\n", "；"])
        self.assertEqual(old_config["adv_clean_settings"]["clean_before_items_adv"], ["冗余文本"])
        self.assertEqual(old_config["adv_delay_settings"]["send_speed_adv"], "慢速")

        # 验证读取与映射正常
        overrides = apply_advanced_mode_defaults(old_config)
        self.assertFalse(overrides["enable_group_split"])
        self.assertEqual(overrides["split_scope"], "all")
        self.assertEqual(overrides["split_chars"], ["\n", "；"])
        self.assertEqual(overrides["clean_before_items"], ["冗余文本"])
        self.assertEqual(overrides["delay_strategy"], "fixed")
        self.assertEqual(overrides["fixed_delay"], 2.5)

    def test_pro_mode_reading(self):
        """测试专业模式配置读取"""
        config = {
            "config_mode": "专业模式",
            "basic_settings": {
                "enable_group_split": True,
                "enable_tts_for_segments": False,
            },
            "split_settings": {
                "split_regex": r"[。？！]+",
            }
        }
        migrate_config(config)
        self.assertTrue(get_cfg(config, is_pro_mode=True, simple_overrides={}, key="enable_group_split"))
        self.assertFalse(get_cfg(config, is_pro_mode=True, simple_overrides={}, key="enable_tts_for_segments"))
        self.assertEqual(get_cfg(config, is_pro_mode=True, simple_overrides={}, key="split_regex"), r"[。？！]+")

    def test_mode_conversion_projects_common_settings_and_preserves_unmapped_runtime_values(self):
        config = {
            "config_mode": "简易模式",
            "simple_settings": {"max_segments_simple": 4, "send_speed": "慢速", "enable_split": False},
            "adv_basic_settings": {}, "adv_split_settings": {}, "adv_delay_settings": {},
            "basic_settings": {}, "split_settings": {}, "delay_settings": {},
        }
        original = convert_config_mode(config)
        config["config_mode"] = "进阶模式"
        overrides = convert_config_mode(config)
        self.assertEqual(config["adv_split_settings"]["max_segments_adv"], 4)
        self.assertEqual(config["adv_delay_settings"]["send_speed_adv"], "慢速")
        self.assertFalse(config["adv_basic_settings"]["enable_group_split_adv"])
        self.assertFalse(overrides["enable_passive_split"])
        self.assertEqual(original, overrides)

    def test_mode_conversion_survives_restart_and_target_edit_drops_only_matching_override(self):
        config = {
            "config_mode": "专业模式", "basic_settings": {"enable_group_split": False},
            "split_settings": {"max_segments": 9}, "delay_settings": {"fixed_delay": 2.5, "delay_strategy": "fixed"},
            "simple_settings": {}, "adv_basic_settings": {}, "adv_split_settings": {}, "adv_delay_settings": {},
        }
        convert_config_mode(config)
        config["config_mode"] = "进阶模式"
        first = convert_config_mode(config)
        config = json.loads(json.dumps(config))
        second = convert_config_mode(config)
        self.assertEqual(config["adv_split_settings"]["max_segments_adv"], 9)
        self.assertEqual(first, second)
        self.assertTrue(second["enable_passive_split"])
        config["adv_split_settings"]["max_segments_adv"] = 3
        config["adv_delay_settings"]["send_speed_adv"] = "快速"
        third = convert_config_mode(config)
        self.assertEqual(third["max_segments"], 3)
        self.assertEqual(third["fixed_delay"], 0.3)
        self.assertTrue(third["enable_passive_split"])

    def test_switch_from_advanced_to_pro_projects_literal_rules_and_honors_new_edits(self):
        config = {
            "config_mode": "进阶模式",
            "adv_split_settings": {"split_chars_adv": ["。", "|", r"\n"]},
            "adv_clean_settings": {"clean_before_items_adv": ["X", "ab"], "clean_after_items_adv": ["[注]"]},
        }
        original = convert_config_mode(config)
        config["config_mode"] = "专业模式"
        self.assertEqual(convert_config_mode(config), original)
        self.assertEqual(config["split_settings"]["split_regex"], original["split_regex"])
        self.assertEqual(config["clean_settings"]["clean_before_regex"], "X|ab")
        self.assertEqual(config["clean_settings"]["clean_after_regex"], r"\[注\]")
        config["split_settings"]["split_regex"] = r"[!?]+"
        config["clean_settings"]["clean_before_regex"] = "PREFIX"
        edited = convert_config_mode(config)
        self.assertEqual(edited["split_regex"], r"[!?]+")
        self.assertEqual(edited["clean_before_mode"], "regex")
        self.assertEqual(edited["clean_after_mode"], "items")
        config["config_mode"] = "进阶模式"
        self.assertEqual(convert_config_mode(config), edited)
        self.assertEqual(config["adv_split_settings"]["split_chars_adv"], ["!", "?"])
        self.assertEqual(config["adv_clean_settings"]["clean_before_items_adv"], ["PREFIX"])

    def test_invalid_mode_marker_seeds_selected_mode_without_overwriting_groups(self):
        config = {
            "config_mode": "专业模式",
            "mode_conversion_state": '{"version":1,"mode":[],"carry":{}}',
            "split_settings": {"max_segments": 11},
        }
        self.assertEqual(convert_config_mode(config)["max_segments"], 11)
        self.assertEqual(json.loads(config["mode_conversion_state"])["mode"], "专业模式")

    def test_all_direct_switches_and_roundtrips_preserve_effective_parameters(self):
        modes = ("简易模式", "进阶模式", "专业模式")
        for source in modes:
            for target in modes:
                if source == target:
                    continue
                with self.subTest(source=source, target=target):
                    config = {
                        "config_mode": source,
                        "simple_settings": {"image_handling": "跟文字一起", "max_segments_simple": 4},
                        "adv_clean_settings": {"clean_before_items_adv": ["X", "ab"]},
                        "adv_delay_settings": {"send_speed_adv": "慢速"},
                        "basic_settings": {"conversation_whitelist": ["test:FriendMessage:1"]},
                        "split_settings": {"split_regex": r"\.\.\.+", "no_split_around": ["例外"]},
                        "delay_settings": {"delay_strategy": "log", "log_factor": 1.7},
                    }
                    before = convert_config_mode(config)
                    config["config_mode"] = target
                    self.assertEqual(convert_config_mode(config), before)
                    restarted = json.loads(json.dumps(config))
                    self.assertEqual(convert_config_mode(restarted), before)
                    self.assertEqual(restarted, config)
                    restarted["config_mode"] = source
                    self.assertEqual(convert_config_mode(restarted), before)

    def test_restore_default_action_resets_only_last_saved_mode_groups(self):
        mode_groups = {
            mode: {group for group, _field in paths.values()}
            for mode, paths in CONFIG_PATHS.items()
        }
        all_mode_groups = set().union(*mode_groups.values())
        for mode in CONFIG_PATHS:
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                path = str(Path(tmp) / "splitter_config.json")
                config = AstrBotConfig(config_path=path, schema=self.schema)
                config["config_mode"] = mode
                convert_config_mode(config)
                before = convert_config_mode(config)

                for group in all_mode_groups:
                    if group in mode_groups[mode]:
                        config[group] = {"user_value": ["remove me"]}
                    else:
                        config[group] = {"keep_value": ["untouched"]}
                config["config_mode"] = RESET_MODE_DEFAULTS
                reset = convert_config_mode(config)

                self.assertEqual(config["config_mode"], mode)
                self.assertEqual(reset, before)
                for group in mode_groups[mode]:
                    self.assertEqual(
                        {
                            **_schema_object_defaults(self.schema[group]),
                            "user_value": ["remove me"],
                        },
                        config[group],
                    )
                for group in all_mode_groups - mode_groups[mode]:
                    self.assertEqual(config[group], {"keep_value": ["untouched"]})
                state = json.loads(config["mode_conversion_state"])
                self.assertTrue(state["defaults_isolated"])
                self.assertEqual(state["carry"], {})

                # The reset persists the selected mode, not the one-shot action.
                reloaded = AstrBotConfig(config_path=path, schema=self.schema)
                self.assertEqual(reloaded["config_mode"], mode)
                self.assertEqual(convert_config_mode(reloaded), before)
                self.assertEqual(json.loads(reloaded["mode_conversion_state"])["carry"], {})

                # A user can edit this mode after reset; the next reload must not reset again.
                edit_group, edit_key = {
                    "简易模式": ("simple_settings", "max_segments_simple"),
                    "进阶模式": ("adv_split_settings", "max_segments_adv"),
                    "专业模式": ("split_settings", "max_segments"),
                }[mode]
                reloaded[edit_group][edit_key] = 4
                reloaded.save_config()
                changed = AstrBotConfig(config_path=path, schema=self.schema)
                self.assertEqual(convert_config_mode(changed)["max_segments"], 4)

    def test_persistent_hidden_rules_preserves_groups_and_clears_carry(self):
        mode_groups = {
            mode: {group for group, _field in paths.values()}
            for mode, paths in CONFIG_PATHS.items()
        }
        all_groups = set().union(*mode_groups.values())
        for mode in CONFIG_PATHS:
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                path = str(Path(tmp) / "splitter_config.json")
                config = AstrBotConfig(config_path=path, schema=self.schema)
                config["config_mode"] = mode
                convert_config_mode(config)

                path_group, path_field = CONFIG_PATHS[mode]["max_segments"]
                config[path_group][path_field] = 5
                for group in all_groups - mode_groups[mode]:
                    if isinstance(config.get(group), dict):
                        config[group]["preserve_probe"] = [mode]

                # Create an inherited override without changing any source groups.
                state = json.loads(config["mode_conversion_state"])
                config["mode_conversion_state"] = json.dumps({
                    **state,
                    "carry": {"max_segments": [99, config[path_group][path_field]]},
                })
                before_groups = {
                    group: json.loads(json.dumps(config.get(group, {})))
                    for group in all_groups
                }
                config["reset_hidden_rules"] = True
                effective = convert_config_mode(config)

                self.assertEqual(config["config_mode"], mode)
                self.assertTrue(config["reset_hidden_rules"])
                for group in all_groups:
                    self.assertEqual(config.get(group, {}), before_groups[group], group)
                self.assertEqual(effective["max_segments"], config[path_group][path_field])
                reset_state = json.loads(config["mode_conversion_state"])
                self.assertEqual(reset_state["carry"], {})
                self.assertTrue(reset_state["defaults_isolated"])

                # The persistent toggle survives reload while keeping visible edits.
                reloaded = AstrBotConfig(config_path=path, schema=self.schema)
                self.assertTrue(reloaded["reset_hidden_rules"])
                self.assertEqual(convert_config_mode(reloaded), effective)
                edit_group, edit_key = {
                    "简易模式": ("simple_settings", "max_segments_simple"),
                    "进阶模式": ("adv_split_settings", "max_segments_adv"),
                    "专业模式": ("split_settings", "max_segments"),
                }[mode]
                reloaded[edit_group][edit_key] = 6
                reloaded.save_config()
                after_edit = AstrBotConfig(config_path=path, schema=self.schema)
                self.assertEqual(convert_config_mode(after_edit)["max_segments"], 6)
                after_edit["reset_hidden_rules"] = False
                after_edit.save_config()
                after_off = AstrBotConfig(config_path=path, schema=self.schema)
                self.assertFalse(after_off["reset_hidden_rules"])
                self.assertEqual(convert_config_mode(after_off)["max_segments"], 6)

    def test_persistent_hidden_rules_with_invalid_or_missing_selection_keeps_toggle_on(self):
        for selection in ("not-a-mode", None):
            with self.subTest(selection=selection):
                config = {
                    "config_mode": "进阶模式",
                    "mode_conversion_state": json.dumps({
                        "version": 1, "mode": "进阶模式", "carry": {},
                        "defaults_isolated": False,
                    }),
                    "adv_split_settings": {"max_segments_adv": 3},
                    "reset_hidden_rules": True,
                }
                expected = convert_config_mode({**config, "reset_hidden_rules": False,
                                                "config_mode": "进阶模式"})
                if selection is None:
                    config.pop("config_mode")
                else:
                    config["config_mode"] = selection
                actual = convert_config_mode(config)
                self.assertEqual(actual, expected)
                self.assertEqual(config["config_mode"], "进阶模式")
                self.assertTrue(config["reset_hidden_rules"])
                self.assertEqual(json.loads(config["mode_conversion_state"])["carry"], {})

    def test_persistent_hidden_rules_mode_switch_does_not_project_or_repeat_carry(self):
        config = {
            "config_mode": "简易模式",
            "simple_settings": {"max_segments_simple": 4},
            "adv_split_settings": {"max_segments_adv": 2},
            "reset_hidden_rules": True,
        }
        convert_config_mode(config)
        config["config_mode"] = "进阶模式"
        result = convert_config_mode(config)
        self.assertEqual(result["max_segments"], 2)
        self.assertEqual(config["simple_settings"]["max_segments_simple"], 4)
        self.assertEqual(config["adv_split_settings"]["max_segments_adv"], 2)
        self.assertTrue(config["reset_hidden_rules"])
        self.assertEqual(json.loads(config["mode_conversion_state"])["carry"], {})

        reloaded = json.loads(json.dumps(config))
        self.assertEqual(convert_config_mode(reloaded), result)
        self.assertEqual(reloaded["adv_split_settings"]["max_segments_adv"], 2)

    def test_switch_on_with_missing_selection_normalizes_saved_mode(self):
        config = {
            "mode_conversion_state": json.dumps({
                "version": 1, "mode": "简易模式", "carry": {"max_segments": [99, 4]},
                "defaults_isolated": False,
            }),
            "simple_settings": {"max_segments_simple": 4},
            "reset_hidden_rules": True,
        }
        result = convert_config_mode(config)
        self.assertEqual(config["config_mode"], "简易模式")
        self.assertEqual(result["max_segments"], 4)
        self.assertTrue(json.loads(config["mode_conversion_state"])["defaults_isolated"])
        self.assertEqual(json.loads(config["mode_conversion_state"])["carry"], {})

    def test_switch_on_persists_invalid_mode_normalization_when_state_is_unchanged(self):
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "splitter_config.json")
            config = AstrBotConfig(config_path=path, schema=self.schema)
            config["config_mode"] = "简易模式"
            config["reset_hidden_rules"] = True
            convert_config_mode(config)
            saved_state = config["mode_conversion_state"]

            config["config_mode"] = "invalid-mode"
            config.save_config()
            reloaded = AstrBotConfig(config_path=path, schema=self.schema)
            self.assertEqual(reloaded["mode_conversion_state"], saved_state)
            convert_config_mode(reloaded)
            self.assertEqual(reloaded["config_mode"], "简易模式")

            persisted = AstrBotConfig(config_path=path, schema=self.schema)
            self.assertEqual(persisted["config_mode"], "简易模式")
            self.assertEqual(persisted["mode_conversion_state"], saved_state)

    def test_switch_on_persists_missing_mode_key_normalization(self):
        config = {
            "mode_conversion_state": json.dumps({
                "version": 1, "mode": "简易模式", "carry": {}, "defaults_isolated": True,
            }),
            "reset_hidden_rules": True,
        }
        convert_config_mode(config)
        self.assertEqual(config["config_mode"], "简易模式")

    def test_restore_arrow_remains_full_reset_with_persistent_switch_on_or_off(self):
        for reset_hidden in (False, True):
            with self.subTest(reset_hidden=reset_hidden):
                config = {
                    "config_mode": "进阶模式",
                    "mode_conversion_state": json.dumps({
                        "version": 1, "mode": "进阶模式", "carry": {},
                        "defaults_isolated": True,
                    }),
                    "adv_split_settings": {"max_segments_adv": 3},
                    "reset_hidden_rules": reset_hidden,
                }
                config["config_mode"] = RESET_MODE_DEFAULTS
                convert_config_mode(config)
                self.assertEqual(config["adv_split_settings"]["max_segments_adv"],
                                 _schema_object_defaults(self.schema["adv_split_settings"])["max_segments_adv"])
                self.assertEqual(config["config_mode"], "进阶模式")
                self.assertEqual(config["reset_hidden_rules"], reset_hidden)
                state = json.loads(config["mode_conversion_state"])
                self.assertEqual(state["carry"], {})
                self.assertTrue(state["defaults_isolated"])

    def test_reset_arrow_without_saved_mode_preserves_groups_and_isolates_when_switch_on(self):
        for reset_hidden in (False, True):
            with self.subTest(reset_hidden=reset_hidden):
                config = {
                    "config_mode": RESET_MODE_DEFAULTS,
                    "simple_settings": {"max_segments_simple": 3},
                    "reset_hidden_rules": reset_hidden,
                }
                convert_config_mode(config)
                self.assertEqual(config["simple_settings"]["max_segments_simple"], 3)
                self.assertEqual(config["config_mode"], "简易模式")
                self.assertEqual(json.loads(config["mode_conversion_state"])["defaults_isolated"], reset_hidden)

    def test_schema_default_action_bootstraps_simple_without_clearing_legacy_data(self):
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "splitter_config.json")
            config = AstrBotConfig(config_path=path, schema=self.schema)
            self.assertEqual(config["config_mode"], RESET_MODE_DEFAULTS)
            config["basic_settings"]["conversation_whitelist"] = ["legacy"]
            config.save_config()

            effective = convert_config_mode(config)
            self.assertEqual(config["config_mode"], "简易模式")
            self.assertEqual(effective["conversation_whitelist"], ["legacy"])
            self.assertFalse(json.loads(config["mode_conversion_state"])["defaults_isolated"])
            reloaded = AstrBotConfig(config_path=path, schema=self.schema)
            self.assertEqual(reloaded["config_mode"], "简易模式")
            self.assertEqual(convert_config_mode(reloaded)["conversation_whitelist"], ["legacy"])

    def test_reset_without_valid_marker_preserves_legacy_groups_and_resolves_simple(self):
        config = {
            "config_mode": RESET_MODE_DEFAULTS,
            "mode_conversion_state": '{"version":1,"mode":[],"carry":{}}',
            "basic_settings": {"conversation_whitelist": ["legacy"]},
            "adv_basic_settings": {"enable_group_split_adv": False},
        }
        effective = convert_config_mode(config)
        self.assertEqual(config["config_mode"], "简易模式")
        self.assertEqual(config["basic_settings"]["conversation_whitelist"], ["legacy"])
        self.assertEqual(config["adv_basic_settings"]["enable_group_split_adv"], False)
        self.assertEqual(effective["conversation_whitelist"], ["legacy"])
        self.assertEqual(json.loads(config["mode_conversion_state"])["mode"], "简易模式")
        self.assertFalse(json.loads(config["mode_conversion_state"])["defaults_isolated"])

        config["config_mode"] = RESET_MODE_DEFAULTS
        config["mode_conversion_state"] = "[]"
        effective = convert_config_mode(config)
        self.assertEqual(config["config_mode"], "简易模式")
        self.assertEqual(effective["conversation_whitelist"], ["legacy"])
        self.assertFalse(json.loads(config["mode_conversion_state"])["defaults_isolated"])

    def test_normal_mode_switch_after_reset_uses_defaults_without_stale_inactive_groups(self):
        config = {
            "config_mode": "进阶模式",
            "adv_split_settings": {"max_segments_adv": 2},
            "basic_settings": {"conversation_whitelist": ["stale"]},
            "simple_settings": {"max_segments_simple": 1},
        }
        convert_config_mode(config)
        config["config_mode"] = RESET_MODE_DEFAULTS
        reset = convert_config_mode(config)
        self.assertEqual(config["adv_split_settings"]["max_segments_adv"], 7)
        self.assertEqual(reset["max_segments"], 7)
        self.assertEqual(reset["conversation_whitelist"], [])
        config["config_mode"] = "专业模式"
        switched = convert_config_mode(config)
        self.assertEqual(switched["max_segments"], reset["max_segments"])
        self.assertEqual(switched["conversation_whitelist"], reset["conversation_whitelist"])

    def test_malformed_marker_does_not_supply_carry_or_isolation(self):
        for marker in (
            "[]", "null", "42",
            '{"version":1,"mode":[],"defaults_isolated":true,"carry":{"split_scope":["all",null]}}',
        ):
            with self.subTest(marker=marker):
                config = {
                    "config_mode": "简易模式",
                    "mode_conversion_state": marker,
                    "basic_settings": {"conversation_whitelist": ["legacy"]},
                }
                result = convert_config_mode(config)
                self.assertEqual(result["split_scope"], "llm_only")
                self.assertEqual(result["conversation_whitelist"], ["legacy"])

    def test_reset_ignores_legacy_clean_rules_without_deleting_them(self):
        config = {
            "config_mode": "简易模式",
            "clean_settings": {"clean_after_items": ["legacy"]},
        }
        self.assertEqual(convert_config_mode(config)["clean_after_items"], ["legacy"])
        config["config_mode"] = RESET_MODE_DEFAULTS
        self.assertEqual(convert_config_mode(config)["clean_after_items"], [])
        self.assertEqual(config["clean_settings"]["clean_after_items"], ["legacy"])
        self.assertEqual(convert_config_mode(json.loads(json.dumps(config)))["clean_after_items"], [])


if __name__ == "__main__":
    unittest.main()
