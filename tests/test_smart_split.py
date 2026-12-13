import unittest

from astrbot.api.message_components import Plain

from splitter.splitter import _process_text_smart, split_chain_smart


def _default_cfg_getter(key, default=None):
    return default


class SmartSplitProtectionTests(unittest.TestCase):
    def test_quote_boundaries(self):
        cases = [
            ["他说：“快走。别回头！”", "门关了。"],
            ["“真的？！”", "「当然！」"],
            ["（她说：“‘走！’现在！”）……", "随后。"],
            ["“快走！”。", "门关了。"],
            ["“快走！”，她喊道。"],
            ["“忘了闭合！", "仍能分段。"],
            ["I'm ready！", "Let's go！"],
            ["‘I’m ready！继续。’", "结束。"],
            ["“快走！”"],
            ["快走！”", "门关了。"],
            ["“走！……”", "随后。"],
            ['"走！"', '"好！"'],
        ]
        for expected in cases:
            with self.subTest(expected=expected):
                segments = split_chain_smart(
                    [Plain("".join(expected))],
                    r"[。？！?!]+",
                    True,
                    {},
                    False,
                    False,
                    _default_cfg_getter,
                )
                self.assertEqual(
                    ["".join(c.text for c in seg) for seg in segments], expected
                )

    def test_quote_in_code_does_not_pair_with_prose(self):
        text = "“未闭合。\n```\n”代码。\n```"
        segments = split_chain_smart(
            [Plain(text)],
            r"。",
            True,
            {},
            False,
            False,
            _default_cfg_getter,
        )
        self.assertEqual(
            [seg[0].text for seg in segments], ["“未闭合。", "\n```\n”代码。\n```"]
        )

    def test_protected_word_after_closing_quote(self):
        text = "“快走！”  她说。"
        segments = split_chain_smart(
            [Plain(text)],
            r"[。！]",
            True,
            {},
            False,
            False,
            _default_cfg_getter,
            no_split_around=["她说"],
        )
        self.assertEqual([seg[0].text for seg in segments], [text])

    def test_unclosed_code_block_at_start_does_not_hang(self):
        """未闭合的代码块在文本开头时应正常返回，不触发死循环。"""
        text = "```python\nprint('hello')\n# missing closing fence"
        segments = []
        buffer = []

        weight = _process_text_smart(
            text,
            r"[。？！?!\n]+",
            segments,
            buffer,
            _default_cfg_getter,
        )

        self.assertEqual(weight, len(text))
        self.assertEqual(segments, [])
        self.assertEqual(len(buffer), 1)
        self.assertEqual(buffer[0].text, text)

    def test_unclosed_code_block_after_newline_preserves_prior_split(self):
        """前置文本正常分段后遇到未闭合代码块，应保留完整代码块并正常退出。"""
        text = "第一句话。\n```js\nconsole.log(1)\n// unclosed"
        chain = [Plain(text)]

        segments = split_chain_smart(
            chain=chain,
            pattern=r"[。？！?!\n]+",
            smart=True,
            strategies={},
            enable_reply=False,
            enable_smart_reply=False,
            cfg_getter=_default_cfg_getter,
        )

        self.assertEqual(len(segments), 2)
        self.assertEqual("".join(c.text for c in segments[0]), "第一句话。\n")
        self.assertEqual(
            "".join(c.text for c in segments[1]),
            "```js\nconsole.log(1)\n// unclosed",
        )

    def test_unclosed_think_block_does_not_hang(self):
        """未闭合的 <think> 块在文本开头和换行后均应正常退出，不触发死循环。"""
        text_at_start = "<think>\n模型思考中断未输出闭合标签"
        segments = []
        buffer = []

        weight = _process_text_smart(
            text_at_start,
            r"[。？！?!\n]+",
            segments,
            buffer,
            _default_cfg_getter,
        )

        self.assertEqual(weight, len(text_at_start))
        self.assertEqual(len(buffer), 1)
        self.assertEqual(buffer[0].text, text_at_start)

        text_after_newline = "说明如下。\n<think>\n第二段未闭合思考。"
        chain_segments = split_chain_smart(
            chain=[Plain(text_after_newline)],
            pattern=r"[。？！?!\n]+",
            smart=True,
            strategies={},
            enable_reply=False,
            enable_smart_reply=False,
            cfg_getter=_default_cfg_getter,
        )
        self.assertEqual(len(chain_segments), 2)
        self.assertEqual("".join(c.text for c in chain_segments[0]), "说明如下。\n")
        self.assertEqual(
            "".join(c.text for c in chain_segments[1]),
            "<think>\n第二段未闭合思考。",
        )

    def test_closed_code_and_think_blocks_still_protected(self):
        """回归测试：已闭合的代码块和 <think> 块内部仍保持不被切分。"""
        text = "开头。\n```python\na = 1。\nb = 2。\n```\n<think>\n内部句号。\n第二行。\n</think>\n结尾。"
        segments = split_chain_smart(
            chain=[Plain(text)],
            pattern=r"[。？！?!\n]+",
            smart=True,
            strategies={},
            enable_reply=False,
            enable_smart_reply=False,
            cfg_getter=_default_cfg_getter,
        )

        joined = ["".join(c.text for c in seg) for seg in segments]
        self.assertEqual(joined[0], "开头。\n")
        self.assertIn("```python\na = 1。\nb = 2。\n```", joined[1])
        self.assertIn("<think>\n内部句号。\n第二行。\n</think>", joined[2])
        self.assertEqual(joined[-1], "结尾。")

    def test_zero_width_regex_match_does_not_hang(self):
        """即使配置了可匹配空字符串的正则，也不会在游标原地无限循环。"""
        text = "测试文本。"
        segments = split_chain_smart(
            chain=[Plain(text)],
            pattern=r"a*",
            smart=True,
            strategies={},
            enable_reply=False,
            enable_smart_reply=False,
            cfg_getter=_default_cfg_getter,
        )
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0][0].text, text)


if __name__ == "__main__":
    unittest.main()
