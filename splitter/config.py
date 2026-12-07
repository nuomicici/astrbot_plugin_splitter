# splitter/config.py
# 配置读取、迁移与模式预设逻辑
import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

from astrbot.api import logger


MODE_STATE_KEY = "mode_conversion_state"
MODE_STATE_VERSION = 1
RESET_MODE_DEFAULTS = "恢复当前模式默认规则"
RESET_HIDDEN_RULES = "reset_hidden_rules"
CONFIG_PATHS = {
    "简易模式": {
        "enable_group_split": ("simple_settings", "enable_split"),
        "enable_proactive_split": ("simple_settings", "enable_proactive_split_simple"),
        "max_segments": ("simple_settings", "max_segments_simple"),
        "inject_kaomoji_prompt": ("simple_settings", "protect_emoji"),
        "clean_before_items": ("simple_settings", "remove_texts_simple"),
        "enable_reply": ("simple_settings", "enable_reply_simple"),
        "image_strategy": ("simple_settings", "image_handling"),
        "delay_strategy": ("simple_settings", "send_speed"),
    },
    "进阶模式": {
        "enable_group_split": ("adv_basic_settings", "enable_group_split_adv"),
        "enable_proactive_split": ("adv_basic_settings", "enable_proactive_split_adv"),
        "split_scope": ("adv_basic_settings", "split_scope_adv"),
        "max_length_no_split": ("adv_basic_settings", "max_length_no_split_adv"),
        "max_length_to_disable": ("adv_basic_settings", "max_length_to_disable_adv"),
        "enable_tts_for_segments": ("adv_basic_settings", "enable_tts_for_segments_adv"),
        "conversation_blacklist": ("adv_basic_settings", "conversation_blacklist_adv"),
        "conversation_whitelist": ("adv_basic_settings", "conversation_whitelist_adv"),
        "split_chars": ("adv_split_settings", "split_chars_adv"),
        "no_split_around": ("adv_split_settings", "no_split_around_adv"),
        "max_segments": ("adv_split_settings", "max_segments_adv"),
        "balanced_split_mode": ("adv_split_settings", "balanced_split_adv"),
        "min_segment_length": ("adv_split_settings", "min_segment_length_adv"),
        "trim_segment_edge_blank_lines": ("adv_split_settings", "trim_segment_edge_blank_lines_adv"),
        "clean_before_items": ("adv_clean_settings", "clean_before_items_adv"),
        "clean_after_items": ("adv_clean_settings", "clean_after_items_adv"),
        "inject_kaomoji_prompt": ("adv_clean_settings", "inject_kaomoji_prompt_adv"),
        "replace_rules": ("adv_clean_settings", "replace_rules_adv"),
        "reverse_replace": ("adv_clean_settings", "reverse_replace_adv"),
        "image_strategy": ("adv_reply_media_settings", "image_strategy_adv"),
        "at_strategy": ("adv_reply_media_settings", "at_strategy_adv"),
        "face_strategy": ("adv_reply_media_settings", "face_strategy_adv"),
        "other_media_strategy": ("adv_reply_media_settings", "other_media_strategy_adv"),
        "enable_reply": ("adv_reply_media_settings", "enable_reply_adv"),
        "enable_smart_reply": ("adv_reply_media_settings", "enable_smart_reply_adv"),
        "delay_strategy": ("adv_delay_settings", "send_speed_adv"),
    },
    "专业模式": {
        **{key: (group, key) for group, keys in {
            "basic_settings": ("enable_group_split", "enable_proactive_split", "split_scope", "max_length_no_split", "max_length_to_disable", "enable_tts_for_segments", "conversation_blacklist", "conversation_whitelist"),
            "split_settings": ("split_regex", "no_split_around", "enable_smart_split", "balanced_split_mode", "max_segments", "min_segment_length", "balanced_split_ratio_min", "balanced_split_ratio_max", "trim_segment_edge_blank_lines"),
            "clean_settings": ("clean_before_regex", "clean_after_regex", "inject_kaomoji_prompt", "replace_rules", "reverse_replace"),
            "reply_media_settings": ("enable_smart_reply", "enable_reply", "image_strategy", "at_strategy", "face_strategy", "other_media_strategy"),
            "delay_settings": ("delay_strategy", "linear_base", "linear_factor", "log_base", "log_factor", "random_min", "random_max", "fixed_delay"),
        }.items() for key in keys},
    },
}
SIMPLE_CHARS = ["。", "？", "！", "?", "!", "；", ";", "\n"]
DEFAULTS = {
    "enable_group_split": True, "enable_proactive_split": True, "split_scope": "llm_only",
    "max_length_no_split": 0, "max_length_to_disable": 0, "enable_tts_for_segments": True,
    "conversation_blacklist": [], "conversation_whitelist": [], "no_split_around": [],
    "split_regex": r"[。？！?!\\\n…]+",
    "enable_smart_split": True, "balanced_split_mode": False, "max_segments": 7,
    "min_segment_length": 10, "balanced_split_ratio_min": 0.4, "balanced_split_ratio_max": 0.9,
    "trim_segment_edge_blank_lines": True, "clean_before_items": [], "clean_after_items": [],
    "clean_before_regex": "", "clean_after_regex": "", "inject_kaomoji_prompt": False,
    "replace_rules": [], "reverse_replace": False, "image_strategy": "单独", "at_strategy": "跟随下段",
    "face_strategy": "嵌入", "other_media_strategy": "跟随下段", "enable_reply": True,
    "enable_smart_reply": False, "delay_strategy": "linear", "linear_base": 0.5,
    "linear_factor": 0.1, "log_base": 0.5, "log_factor": 0.8, "random_min": 1.0,
    "random_max": 3.0, "fixed_delay": 1.5,
}
DELAY_PARAMS = {"linear_base", "linear_factor", "log_base", "log_factor",
                "random_min", "random_max", "fixed_delay"}
PHASES = ("clean_before", "clean_after")


def build_simple_split_pattern(chars: list) -> str:
    """沿用列表模式的转义及长分隔符优先逻辑。"""
    escaped = [re.escape(str(c).replace("\\n", "\n").replace("\\t", "\t")) for c in chars if c]
    escaped.sort(key=len, reverse=True)
    return _printable_regex("(?:{})+".format("|".join(escaped))) if escaped else r"[\n]+"


def _printable_regex(pattern: str) -> str:
    return pattern.replace("\\\n", r"\n").replace("\\\t", r"\t")


def _mode_scoped_config(config: dict, mode: str) -> dict:
    """隔离恢复默认后的当前模式，防止其他模式遗留配置覆盖其预设。"""
    scoped = {}
    for group, field in CONFIG_PATHS[mode].values():
        values = config.get(group)
        if isinstance(values, dict) and field in values:
            scoped.setdefault(group, {})[field] = values[field]
    return scoped


def _schema_group_defaults(group_schema: dict) -> dict:
    """展开 AstrBot object 分组的 schema 默认值，避免硬编码第二份配置。"""
    def value_for(item: dict) -> Any:
        if "default" in item:
            return deepcopy(item["default"])
        if item.get("type") == "object":
            return {key: value_for(value) for key, value in item.get("items", {}).items()}
        if item.get("type") == "template_list":
            return []
        return None

    return {
        key: value_for(item)
        for key, item in group_schema.get("items", {}).items()
    }


def _reset_mode_settings(config: dict, mode: str) -> None:
    schema = getattr(config, "schema", None)
    if not isinstance(schema, dict):
        schema_path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        with schema_path.open(encoding="utf-8") as file:
            schema = json.load(file)

    expected_condition = {"config_mode": mode}
    for key, group_schema in schema.items():
        if group_schema.get("condition") != expected_condition:
            continue
        defaults = _schema_group_defaults(group_schema)
        current = config.get(key)
        if isinstance(current, dict):
            current.update(defaults)
        else:
            config[key] = defaults


def _native_values(config: dict, mode: str, isolated: bool = False) -> dict:
    if isolated:
        config = _mode_scoped_config(config, mode)
    is_pro = mode == "专业模式"
    presets = {}
    if mode == "简易模式":
        presets = apply_simple_mode_defaults(config)
    elif mode == "进阶模式":
        presets = apply_advanced_mode_defaults(config)
    values = {key: get_cfg(config, is_pro, presets, key, default) for key, default in DEFAULTS.items()}
    values["enable_passive_split"] = is_pro or bool(values["enable_group_split"])
    if not is_pro:
        values["split_regex"] = build_simple_split_pattern(presets["split_chars"])
    for phase in PHASES:
        values[f"{phase}_mode"] = "regex" if is_pro else "items"
        inactive = f"{phase}_items" if is_pro else f"{phase}_regex"
        values[inactive] = [] if is_pro else ""
    return values


def _path_for(mode: str, key: str) -> tuple[str, str] | None:
    """将隐藏的行为参数关联到能替换该行为的可见选项。"""
    paths = CONFIG_PATHS[mode]
    if key == "enable_passive_split":
        key = "enable_group_split"
    elif key in DELAY_PARAMS and mode != "专业模式":
        key = "delay_strategy"
    elif key == "split_regex" and mode != "专业模式":
        key = "split_chars"
    else:
        for phase in PHASES:
            if key.startswith(phase + "_"):
                key = f"{phase}_{'regex' if mode == '专业模式' else 'items'}"
                break
    return paths.get(key)


def _read_path(config: dict, path: tuple[str, str]) -> Any:
    group = config.get(path[0], {})
    return group.get(path[1]) if isinstance(group, dict) else None


def _literal_regex(pattern: str) -> str | None:
    """只反解确切可识别的转义字面量。"""
    def unescape(match: re.Match) -> str:
        char = match[1]
        return {"n": "\n", "t": "\t"}.get(char, char)

    value = re.sub(r"\\(.)", unescape, pattern, flags=re.DOTALL)
    return value if _printable_regex(re.escape(value)) == pattern else None


def _literal_split_chars(pattern: str) -> list[str]:
    if pattern == r"[\n]+":
        return ["\n"]
    if isinstance(pattern, str) and pattern.startswith("(?:") and pattern.endswith(")+"):
        parts = re.findall(r"(?:\\.|[^\\|])+", pattern[3:-2], flags=re.DOTALL)
        chars = [_literal_regex(part) for part in parts]
        if chars and all(chars) and build_simple_split_pattern(chars) == pattern:
            return chars
    # 常见、无转义或范围的单字符集合。其余正则由运行时原样保留。
    if isinstance(pattern, str) and pattern.startswith("[") and pattern.endswith("]+"):
        chars = list(pattern[1:-2])
        if chars and not any(c in r"\\[]^-" for c in chars):
            return chars
    return []


def _project_settings(config: dict, mode: str, effective: dict) -> None:
    projected = dict(effective)
    if mode != "专业模式":
        projected["split_chars"] = _literal_split_chars(effective["split_regex"])
        strategy = effective["delay_strategy"]
        fixed = effective["fixed_delay"]
        projected["delay_strategy"] = (
            ("快速" if isinstance(fixed, (int, float)) and fixed < 1.4 else "慢速")
            if strategy == "fixed" else "自然"
        )
        if mode == "简易模式":
            projected["image_strategy"] = "单独发" if effective["image_strategy"] == "单独" else "跟文字一起"
        else:
            projected["split_scope"] = "仅AI回复" if effective["split_scope"] == "llm_only" else "全部输出"
            if effective["image_strategy"] == "嵌入":
                projected["image_strategy"] = "跟随下段"
    for phase in PHASES:
        if mode == "专业模式" and effective[f"{phase}_mode"] == "items":
            # 展示普通文本对应的正则；多次顺序删除仍在运行时按原顺序执行。
            regex = "|".join(re.escape(item) for item in effective[f"{phase}_items"] if item)
            projected[f"{phase}_regex"] = _printable_regex(regex)
        elif mode != "专业模式" and effective[f"{phase}_mode"] == "regex":
            literal = _literal_regex(effective[f"{phase}_regex"]) if effective[f"{phase}_regex"] else None
            projected[f"{phase}_items"] = [literal] if literal else []
    for key, (group, field) in CONFIG_PATHS[mode].items():
        if not isinstance(config.get(group), dict):
            config[group] = {}
        config[group][field] = deepcopy(projected[key])


def _active_carry(config: dict, mode: str, carry: dict, native: dict) -> dict:
    active = {}
    for key, entry in carry.items():
        if key not in native or not isinstance(entry, list) or len(entry) != 2:
            continue
        path = _path_for(mode, key)
        value, anchor = entry
        if path is None or _read_path(config, path) == anchor:
            active[key] = [value, anchor]
    return active


def convert_config_mode(config: dict) -> dict:
    """返回当前生效参数，按需转换模式或恢复当前模式的默认规则。"""
    selection = config.get("config_mode", "简易模式")
    raw = config.get(MODE_STATE_KEY, "")
    try:
        state = json.loads(raw) if isinstance(raw, str) else {}
    except ValueError:
        state = {}
    valid_state = isinstance(state, dict) and state.get("version") == MODE_STATE_VERSION
    saved_mode = state.get("mode") if valid_state else None
    saved_mode = saved_mode if isinstance(saved_mode, str) and saved_mode in CONFIG_PATHS else None
    if saved_mode is None:
        state = {}

    reset_hidden = config.get(RESET_HIDDEN_RULES) is True
    force_save = False
    selected_reset = False
    if reset_hidden:
        # This action only clears inherited runtime overrides. The selected mode's
        # submitted group values are already the editable settings to preserve.
        config[RESET_HIDDEN_RULES] = False
        force_save = True
        if "config_mode" in config and isinstance(selection, str) and selection in CONFIG_PATHS:
            mode = selection
            old_mode, isolated, carry = mode, True, {}
            selected_reset = True

        if not selected_reset:
            # Sentinel, missing, or invalid selection: consume the toggle without
            # interpreting a simultaneous stock reset arrow as a reset request.
            selection = saved_mode or "简易模式"
            config["config_mode"] = selection

    if not selected_reset:
        if selection == RESET_MODE_DEFAULTS:
            mode = saved_mode or "简易模式"
            if saved_mode:
                _reset_mode_settings(config, mode)
            old_mode, isolated, carry = mode, saved_mode is not None, {}
        else:
            mode = selection if isinstance(selection, str) and selection in CONFIG_PATHS else "简易模式"
            old_mode = saved_mode or mode
            isolated = state.get("defaults_isolated") is True
            carry = state.get("carry", {})

    if mode != selection:
        config["config_mode"] = mode
    native = _native_values(config, old_mode, isolated=isolated)
    active = _active_carry(config, old_mode, carry, native) if isinstance(carry, dict) else {}
    effective = {**native, **{key: entry[0] for key, entry in active.items()}}
    if mode != old_mode:
        _project_settings(config, mode, effective)
        native = _native_values(config, mode)
        active = {
            key: [value, _read_path(config, path) if (path := _path_for(mode, key)) else None]
            for key, value in effective.items() if value != native[key]
        }
    serialized = json.dumps(
        {
            "version": MODE_STATE_VERSION,
            "mode": mode,
            "carry": active,
            "defaults_isolated": isolated and mode == old_mode,
        },
        ensure_ascii=False, separators=(",", ":"), sort_keys=True,
    )
    if serialized != raw or mode != selection or force_save:
        config[MODE_STATE_KEY] = serialized
        saver = getattr(config, "save_config", None)
        if callable(saver):
            try:
                saver()
            except OSError:
                logger.warning("[Splitter] 配置模式转换状态保存失败", exc_info=True)
    return deepcopy({**native, **{key: entry[0] for key, entry in active.items()}})


def get_cfg(config: dict, is_pro_mode: bool, simple_overrides: dict, key: str, default: Any = None) -> Any:
    """从嵌套或扁平结构中获取配置项。简易/进阶模式下优先从 simple_overrides 获取预设值。"""
    if not is_pro_mode and key in simple_overrides:
        return simple_overrides[key]

    categories = [
        "basic_settings", "split_settings", "clean_settings",
        "reply_media_settings", "delay_settings"
    ]
    for cat in categories:
        cat_obj = config.get(cat)
        if isinstance(cat_obj, dict) and key in cat_obj:
            return cat_obj[key]

    return config.get(key, default)


def get_simple_cfg(config: dict, key: str, default: Any = None) -> Any:
    """从简易设置分组中获取配置项。"""
    simple = config.get("simple_settings")
    if isinstance(simple, dict) and key in simple:
        return simple[key]
    return default


def get_adv_cfg(config: dict, key: str, default: Any = None) -> Any:
    """从进阶设置分组（模块化分组或旧 advanced_settings）中获取配置项。"""
    adv_categories = [
        "adv_basic_settings", "adv_split_settings", "adv_clean_settings",
        "adv_reply_media_settings", "adv_delay_settings"
    ]
    for cat in adv_categories:
        cat_obj = config.get(cat)
        if isinstance(cat_obj, dict) and key in cat_obj:
            return cat_obj[key]

    adv = config.get("advanced_settings")
    if isinstance(adv, dict) and key in adv:
        return adv[key]
    return config.get(key, default)


def apply_simple_mode_defaults(config: dict) -> dict:
    """将简易模式的用户友好配置映射为内部参数，返回 overrides 字典。"""
    overrides: dict = {}

    overrides["enable_group_split"] = get_simple_cfg(config, "enable_split", True)
    overrides["enable_proactive_split"] = get_simple_cfg(config, "enable_proactive_split_simple", True)
    overrides["max_segments"] = get_simple_cfg(config, "max_segments_simple", 5)
    overrides["inject_kaomoji_prompt"] = get_simple_cfg(config, "protect_emoji", False)

    img = get_simple_cfg(config, "image_handling", "单独发")
    overrides["image_strategy"] = "单独" if img == "单独发" else "跟随下段"
    overrides["clean_before_items"] = get_simple_cfg(config, "remove_texts_simple", [])

    speed = get_simple_cfg(config, "send_speed", "自然")
    if speed == "快速":
        overrides["delay_strategy"] = "fixed"
        overrides["fixed_delay"] = 0.3
    elif speed == "慢速":
        overrides["delay_strategy"] = "fixed"
        overrides["fixed_delay"] = 2.5
    else:
        overrides["delay_strategy"] = "linear"
        overrides["linear_base"] = 0.5
        overrides["linear_factor"] = 0.1

    overrides["split_mode"] = "simple"
    overrides["split_chars"] = ["。", "？", "！", "?", "!", "；", ";", "\n"]
    overrides["enable_smart_split"] = True
    overrides["balanced_split_mode"] = True
    overrides["split_scope"] = "llm_only"
    overrides["enable_reply"] = get_simple_cfg(config, "enable_reply_simple", True)
    overrides["enable_smart_reply"] = False
    overrides["at_strategy"] = "跟随下段"
    overrides["face_strategy"] = "嵌入"
    overrides["other_media_strategy"] = "跟随下段"
    overrides["trim_segment_edge_blank_lines"] = True
    overrides["max_length_no_split"] = 0
    overrides["max_length_to_disable"] = 0
    overrides["min_segment_length"] = 10
    overrides["balanced_split_ratio_min"] = 0.4
    overrides["balanced_split_ratio_max"] = 0.9
    overrides["enable_tts_for_segments"] = True

    logger.info("[Splitter] 当前为简易模式，已应用预设配置")
    return overrides


def apply_advanced_mode_defaults(config: dict) -> dict:
    """将进阶模式的配置映射为内部参数，返回 overrides 字典。"""
    overrides: dict = {}

    overrides["enable_group_split"] = get_adv_cfg(config, "enable_group_split_adv", True)
    overrides["enable_proactive_split"] = get_adv_cfg(config, "enable_proactive_split_adv", True)
    scope = get_adv_cfg(config, "split_scope_adv", "仅AI回复")
    overrides["split_scope"] = "llm_only" if scope == "仅AI回复" else "all"

    overrides["split_mode"] = "simple"
    overrides["split_chars"] = get_adv_cfg(config, "split_chars_adv", ["。", "？", "！", "?", "!", "；", ";", "\n"])
    overrides["no_split_around"] = get_adv_cfg(config, "no_split_around_adv", [])
    overrides["max_segments"] = get_adv_cfg(config, "max_segments_adv", 7)
    overrides["enable_smart_split"] = True
    overrides["balanced_split_mode"] = get_adv_cfg(config, "balanced_split_adv", True)
    overrides["min_segment_length"] = get_adv_cfg(config, "min_segment_length_adv", 10)
    overrides["balanced_split_ratio_min"] = 0.4
    overrides["balanced_split_ratio_max"] = 0.9
    overrides["trim_segment_edge_blank_lines"] = get_adv_cfg(config, "trim_segment_edge_blank_lines_adv", True)

    overrides["clean_before_items"] = get_adv_cfg(config, "clean_before_items_adv", [])
    overrides["clean_after_items"] = get_adv_cfg(config, "clean_after_items_adv", [])
    overrides["inject_kaomoji_prompt"] = get_adv_cfg(config, "inject_kaomoji_prompt_adv", False)
    overrides["replace_rules"] = get_adv_cfg(config, "replace_rules_adv", [])
    overrides["reverse_replace"] = get_adv_cfg(config, "reverse_replace_adv", False)

    overrides["image_strategy"] = get_adv_cfg(config, "image_strategy_adv", "单独")
    overrides["at_strategy"] = get_adv_cfg(config, "at_strategy_adv", "跟随下段")
    overrides["face_strategy"] = get_adv_cfg(config, "face_strategy_adv", "嵌入")
    overrides["other_media_strategy"] = get_adv_cfg(config, "other_media_strategy_adv", "跟随下段")

    overrides["enable_reply"] = get_adv_cfg(config, "enable_reply_adv", True)
    overrides["enable_smart_reply"] = get_adv_cfg(config, "enable_smart_reply_adv", False)

    overrides["conversation_blacklist"] = get_adv_cfg(config, "conversation_blacklist_adv", [])
    overrides["conversation_whitelist"] = get_adv_cfg(config, "conversation_whitelist_adv", [])

    speed = get_adv_cfg(config, "send_speed_adv", "自然")
    if speed == "快速":
        overrides["delay_strategy"] = "fixed"
        overrides["fixed_delay"] = 0.3
    elif speed == "慢速":
        overrides["delay_strategy"] = "fixed"
        overrides["fixed_delay"] = 2.5
    else:
        overrides["delay_strategy"] = "linear"
        overrides["linear_base"] = 0.5
        overrides["linear_factor"] = 0.1

    overrides["max_length_no_split"] = get_adv_cfg(config, "max_length_no_split_adv", 0)
    overrides["max_length_to_disable"] = get_adv_cfg(config, "max_length_to_disable_adv", 0)
    overrides["enable_tts_for_segments"] = get_adv_cfg(config, "enable_tts_for_segments_adv", True)

    logger.info("[Splitter] 当前为进阶模式，已应用预设配置")
    return overrides


def migrate_config(config: dict) -> None:
    """处理旧版本配置数据类型冲突及嵌套迁移，就地修改 config。"""
    # 1. 键名迁移: clean_items -> clean_before_items
    if "clean_items" in config and "clean_before_items" not in config:
        logger.info("[Splitter] 迁移旧配置项 clean_items 至 clean_before_items")
        config["clean_before_items"] = config.pop("clean_items")

    # 1.5. 为旧 replace_rules 数据补充 __template_key
    for rules_key in ["replace_rules", "replace_rules_adv"]:
        rules = config.get(rules_key)
        if not isinstance(rules, list):
            for cat in ["clean_settings", "advanced_settings", "adv_clean_settings"]:
                cat_obj = config.get(cat)
                if isinstance(cat_obj, dict):
                    rules = cat_obj.get(rules_key)
                    if isinstance(rules, list):
                        for rule in rules:
                            if isinstance(rule, dict) and "__template_key" not in rule:
                                rule["__template_key"] = "replace_rule"
        elif isinstance(rules, list):
            for rule in rules:
                if isinstance(rule, dict) and "__template_key" not in rule:
                    rule["__template_key"] = "replace_rule"

    # 1.8. 进阶模式结构迁移：若存在旧 advanced_settings 字典，将其平滑迁移至模块化进阶分组中
    adv_old = config.get("advanced_settings")
    if isinstance(adv_old, dict):
        adv_groups = {
            "adv_basic_settings": [
                "enable_group_split_adv", "enable_proactive_split_adv", "split_scope_adv",
                "max_length_no_split_adv", "max_length_to_disable_adv", "enable_tts_for_segments_adv",
                "conversation_blacklist_adv", "conversation_whitelist_adv"
            ],
            "adv_split_settings": [
                "split_chars_adv", "no_split_around_adv", "max_segments_adv",
                "balanced_split_adv", "min_segment_length_adv", "trim_segment_edge_blank_lines_adv"
            ],
            "adv_clean_settings": [
                "clean_before_items_adv", "clean_after_items_adv", "inject_kaomoji_prompt_adv",
                "replace_rules_adv", "reverse_replace_adv"
            ],
            "adv_reply_media_settings": [
                "enable_reply_adv", "enable_smart_reply_adv", "image_strategy_adv",
                "at_strategy_adv", "face_strategy_adv", "other_media_strategy_adv"
            ],
            "adv_delay_settings": [
                "send_speed_adv"
            ]
        }
        for g_name, g_keys in adv_groups.items():
            if g_name not in config or not isinstance(config[g_name], dict):
                config[g_name] = {}
            for k in g_keys:
                if k in adv_old and k not in config[g_name]:
                    config[g_name][k] = adv_old.pop(k)
        if not adv_old:
            config.pop("advanced_settings", None)

    # 2. 结构迁移：将顶层扁平配置移入嵌套对象
    mapping = {
        "simple_settings": ["enable_split", "max_segments_simple", "send_speed", "protect_emoji",
                            "image_handling", "enable_reply_simple", "enable_proactive_split_simple",
                            "remove_texts_simple"],
        "adv_basic_settings": ["enable_group_split_adv", "enable_proactive_split_adv", "split_scope_adv",
                               "max_length_no_split_adv", "max_length_to_disable_adv", "enable_tts_for_segments_adv",
                               "conversation_blacklist_adv", "conversation_whitelist_adv"],
        "adv_split_settings": ["split_chars_adv", "no_split_around_adv", "max_segments_adv",
                               "balanced_split_adv", "min_segment_length_adv", "trim_segment_edge_blank_lines_adv"],
        "adv_clean_settings": ["clean_before_items_adv", "clean_after_items_adv", "inject_kaomoji_prompt_adv",
                               "replace_rules_adv", "reverse_replace_adv"],
        "adv_reply_media_settings": ["enable_reply_adv", "enable_smart_reply_adv", "image_strategy_adv",
                                     "at_strategy_adv", "face_strategy_adv", "other_media_strategy_adv"],
        "adv_delay_settings": ["send_speed_adv"],
        "basic_settings": ["enable_group_split", "enable_proactive_split", "split_scope",
                           "max_length_no_split", "max_length_to_disable", "enable_tts_for_segments",
                           "conversation_blacklist", "conversation_whitelist"],
        "split_settings": ["split_mode", "split_chars", "split_regex", "no_split_around",
                           "enable_smart_split", "balanced_split_mode", "max_segments",
                           "min_segment_length", "balanced_split_ratio_min", "balanced_split_ratio_max",
                           "trim_segment_edge_blank_lines"],
        "clean_settings": ["clean_before_items", "clean_after_items", "clean_before_regex",
                           "clean_after_regex", "inject_kaomoji_prompt", "replace_rules", "reverse_replace"],
        "reply_media_settings": ["enable_smart_reply", "enable_reply", "image_strategy",
                                 "at_strategy", "face_strategy", "other_media_strategy"],
        "delay_settings": ["delay_strategy", "linear_base", "linear_factor", "log_base",
                           "log_factor", "random_min", "random_max", "fixed_delay"],
    }

    list_fields = {
        "split_chars", "clean_before_items", "clean_after_items",
        "conversation_blacklist", "conversation_whitelist", "remove_texts_simple",
        "split_chars_adv", "no_split_around", "no_split_around_adv",
        "clean_before_items_adv", "clean_after_items_adv",
        "conversation_blacklist_adv", "conversation_whitelist_adv",
    }

    for cat, keys in mapping.items():
        if cat not in config or not isinstance(config[cat], dict):
            config[cat] = {}
        for key in keys:
            if key in config and key != cat:
                val = config.pop(key)
                if key in list_fields:
                    if isinstance(val, str):
                        val = [val] if key != "split_chars" else list(val)
                    elif isinstance(val, list):
                        val = [str(i) for i in val if i is not None]
                config[cat][key] = val
