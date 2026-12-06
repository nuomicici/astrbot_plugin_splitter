import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot.api import AstrBotConfig
from astrbot.api.event import MessageChain
from astrbot.api.message_components import Plain

from main import MessageSplitterPlugin


class ProactiveSendTests(unittest.IsolatedAsyncioTestCase):
    """回归测试：主动发送（Context.send_message）应被分段处理。

    框架对主动发送的消息不经过流水线，on_decorating_result 钩子无法触发。
    插件通过劫持 Context.send_message 实现主动发送分段。
    """

    def _make_plugin(self, enable_proactive=True):
        original_send = AsyncMock()
        ctx = SimpleNamespace(send_message=original_send)
        plugin = MessageSplitterPlugin(ctx, {
            "config_mode": "专业模式",
            "basic_settings": {"enable_proactive_split": enable_proactive},
            "delay_settings": {"delay_strategy": "fixed", "fixed_delay": 0},
        })
        return plugin, original_send

    async def test_send_message_patched_on_loaded_when_enabled(self):
        plugin, _ = self._make_plugin(enable_proactive=True)
        await plugin._on_loaded()
        # 劫持后 context.send_message 已被替换，且原始实现已保存
        self.assertTrue(getattr(plugin.context, "_splitter_send_patched", False))
        self.assertTrue(
            hasattr(plugin.context, "_splitter_original_send_message")
        )

    async def test_send_message_not_patched_when_disabled(self):
        plugin, original_send = self._make_plugin(enable_proactive=False)
        await plugin._on_loaded()
        self.assertFalse(getattr(plugin.context, "_splitter_send_patched", False))
        # send_message 仍为原始引用
        self.assertIs(plugin.context.send_message, original_send)

    async def test_proactive_result_sends_all_segments(self):
        plugin, original_send = self._make_plugin(enable_proactive=True)
        long_text = "第一句。第二句。第三句。第四句。"

        syn_event = SimpleNamespace(
            unified_msg_origin="aiocqhttp:GroupMessage:100",
            message_obj=SimpleNamespace(message_id="", group_id="100"),
        )
        syn_result = SimpleNamespace(chain=[Plain(long_text)])

        await plugin._do_split_and_send(syn_event, syn_result, is_proactive=True)

        # 主动发送应至少调用原始 send_message 多次（被分段）
        self.assertGreater(original_send.await_count, 1)
        # syn_result.chain 应被清空（主动发送无 respond stage 托底）
        self.assertEqual(syn_result.chain, [])

    async def test_patched_send_message_reentry_guard(self):
        """分段内部回调原始 send_message 时不应再次进入拦截逻辑。"""
        plugin, original_send = self._make_plugin(enable_proactive=True)
        await plugin._on_loaded()
        patched = plugin.context.send_message

        # 模拟分段内部发送：设置 inhibiting 标记后调用 patched
        token = plugin._proactive_inhibit.set(True)
        try:
            await patched("aiocqhttp:GROUP_MESSAGE:1", MessageChain(chain=[Plain("x")]))
        finally:
            plugin._proactive_inhibit.reset(token)

        # 应直接调用 original_send 一次，且 _handle_proactive_send 未被触发
        self.assertEqual(original_send.await_count, 1)

    async def test_hot_reload_uses_new_instance_then_disables_interception(self):
        old, original = self._make_plugin()
        ctx = old.context
        await old.initialize()
        first_wrapper = ctx.send_message
        await old.terminate()
        self.assertIs(ctx.send_message, original)

        new = MessageSplitterPlugin(ctx, {"config_mode": "进阶模式"})
        await new.initialize()
        self.assertIsNot(ctx.send_message, first_wrapper)
        await old.terminate()
        chain = MessageChain(chain=[Plain("测试")])
        with patch("splitter.proactive.handle_proactive_send", new_callable=AsyncMock) as handle:
            handle.return_value = True
            self.assertTrue(await ctx.send_message("test:FriendMessage:1", chain))
            handle.assert_awaited_once_with(new, "test:FriendMessage:1", chain)

        await new.terminate()
        disabled = MessageSplitterPlugin(ctx, {
            "config_mode": "简易模式",
            "simple_settings": {"enable_proactive_split_simple": False},
        })
        await disabled.initialize()
        self.assertIs(ctx.send_message, original)

    async def test_switch_preserves_sent_segments_and_intervals_after_sdk_reload(self):
        schema_path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "splitter_config.json")
            config = AstrBotConfig(config_path=path, schema=schema)
            config["config_mode"] = "专业模式"
            config["split_settings"].update(split_regex=r"作结束\|{1,2}", enable_smart_split=False)
            config["clean_settings"].update(clean_before_regex=r"<hide>.*?</hide>", clean_after_regex=r"\[尾注\]")
            config["delay_settings"].update(delay_strategy="fixed", fixed_delay=1.27)
            config.save_config()

            async def send_with(loaded_config):
                send = AsyncMock()
                plugin = MessageSplitterPlugin(SimpleNamespace(send_message=send), loaded_config)
                event = SimpleNamespace(
                    unified_msg_origin="test:FriendMessage:1",
                    message_obj=SimpleNamespace(message_id="", group_id=None),
                )
                result = SimpleNamespace(
                    chain=[Plain("首段[尾注]作结束|<hide>暂不展示</hide>次段作结束|末段")]
                )
                with patch("main.asyncio.sleep", new_callable=AsyncMock) as sleep:
                    await plugin._do_split_and_send(event, result, is_proactive=True)
                self.assertEqual(result.chain, [])
                return (
                    ["".join(part.text for part in c.args[1].chain) for c in send.await_args_list],
                    [c.args[0] for c in sleep.await_args_list],
                )

            baseline = await send_with(config)
            self.assertEqual(len(baseline[0]), 3)
            self.assertEqual(baseline[1], [1.27, 1.27])
            self.assertNotIn("暂不展示", "".join(baseline[0]))
            self.assertNotIn("[尾注]", "".join(baseline[0]))
            for mode in ("简易模式", "进阶模式", "专业模式"):
                with self.subTest(mode=mode):
                    saved = AstrBotConfig(config_path=path, schema=schema)
                    saved["config_mode"] = mode
                    saved.save_config()
                    self.assertEqual(await send_with(AstrBotConfig(config_path=path, schema=schema)), baseline)
                    self.assertEqual(await send_with(AstrBotConfig(config_path=path, schema=schema)), baseline)


if __name__ == "__main__":
    unittest.main()
