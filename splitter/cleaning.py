"""Shared outgoing text policy. Never run image/reply/TTS/transport logic here."""
import re
from dataclasses import dataclass
from typing import Callable, Optional

from astrbot.api.message_components import Plain, Reply

from .splitter import compile_replace_rules, unescape_replace_str


def _compile_remover(value, key, warn):
    if not value:
        return None
    try:
        pattern = re.compile(value, re.DOTALL)
    except (re.error, TypeError):
        # Log the name, not the configured pattern or the user's message.
        warn(f"[Splitter] 无效的 {key}，本条忽略此规则")
        return None
    return lambda text: pattern.sub("", text)


def _literal_remover(items):
    items = tuple(item for item in (items or []) if isinstance(item, str) and item)
    if not items:
        return None

    def remove(text):
        for item in items:
            text = text.replace(item, "")
        return text

    return remove


def _replacement(rules):
    mapping = {}
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        find, sub = rule.get("find"), rule.get("replace", "")
        if isinstance(find, str) and find and isinstance(sub, str):
            mapping[unescape_replace_str(find)] = unescape_replace_str(sub)
    if not mapping:
        return None
    return compile_replace_rules(mapping.items())


def transform_plain(chain, *steps):
    """Copy on write: preserve text boundaries, Plain metadata and non-text identity."""
    steps = tuple(step for step in steps if step is not None)
    if not steps:
        return list(chain)
    out = []
    for part in chain:
        if isinstance(part, Plain) and part.text:
            text = part.text
            for step in steps:
                text = step(text)
            if text != part.text:
                # copy.copy(Plain) aliases __dict__ on Pydantic v1 (AstrBot Python 3.12).
                clone = getattr(part, "model_copy", None) or part.copy
                part = clone(update={"text": text})
        out.append(part)
    return out


def has_payload(chain):
    return any(
        bool(c.text.replace("\u200b", "").strip()) if isinstance(c, Plain)
        else not isinstance(c, Reply)
        for c in chain
    )


@dataclass
class PreparedOutput:
    """Only before-cleaning feeds length thresholds; after-cleaning belongs to each output."""
    mode: str
    chain: list
    should_split: bool
    after: Optional[Callable[[str], str]]
    changed_before: bool

    def finish(self, chain):
        return transform_plain(chain, self.after)

    def unsplit(self):
        out = self.finish(self.chain)
        # A rule that removes the entire payload must not yield an empty/quote-only send.
        changed = self.changed_before or any(a is not b for a, b in zip(out, self.chain))
        if changed:
            out = [c for c in out if not isinstance(c, Plain) or c.text]
            if not has_payload(out):
                return []
        return out


def prepare_output(chain, get_cfg, pro_mode, warn):
    mode = "regex" if pro_mode else get_cfg("split_mode", "regex")
    if mode == "simple":
        before = _literal_remover(get_cfg("clean_before_items", []))
        after = _literal_remover(get_cfg("clean_after_items", []))
    else:
        before = _compile_remover(get_cfg("clean_before_regex", ""), "clean_before_regex", warn)
        after = _compile_remover(get_cfg("clean_after_regex", ""), "clean_after_regex", warn)
    cleaned = transform_plain(chain, _replacement(get_cfg("replace_rules", [])), before)
    size = sum(len(c.text) for c in cleaned if isinstance(c, Plain))
    low, high = get_cfg("max_length_no_split", 0), get_cfg("max_length_to_disable", 0)
    split = not ((low > 0 and size < low) or (high > 0 and size > high))
    return PreparedOutput(mode, cleaned, split, after, any(a is not b for a, b in zip(cleaned, chain)))
