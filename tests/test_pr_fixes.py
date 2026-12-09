import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot.api.event import MessageChain
from astrbot.api.message_components import Plain

from main import MessageSplitterPlugin


class ReplyDetectionAndHotReloadTests(unittest.IsolatedAsyncioTestCase):
    """回归测试：PR #36 AI 回复识别兜底 & PR #38 主动发送热重载清理。"""

    def test_rebuilt_result_falls_back_to_event_llm_reply_flag(self):
        plugin = MessageSplitterPlugin(SimpleNamespace(), {"config_mode": "专业模式"})
        event = SimpleNamespace(__is_llm_reply=True)

        # 模拟其他插件重建 MessageEventResult：is_model_result() 返回 False，
        # result_content_type 为 GENERAL_RESULT
        rebuilt_result = SimpleNamespace(
            is_model_result=lambda: False,
            result_content_type=SimpleNamespace(name="GENERAL_RESULT"),
        )
        self.assertTrue(plugin._is_model_generated_reply(event, rebuilt_result))

        # 两个均非 AI 回复信号时应返回 False
        non_llm_event = SimpleNamespace(__is_llm_reply=False)
        self.assertFalse(plugin._is_model_generated_reply(non_llm_event, rebuilt_result))

        # is_model_result() 抛异常时继续向后兜底
        broken_result = SimpleNamespace(
            is_model_result=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
            result_content_type=SimpleNamespace(name="LLM_RESULT"),
        )
        self.assertTrue(plugin._is_model_generated_reply(non_llm_event, broken_result))

    async def test_hot_reload_rebinds_owner_and_restores_on_disable(self):
        original = AsyncMock()
        ctx = SimpleNamespace(send_message=original)

        old_plugin = MessageSplitterPlugin(ctx, {"config_mode": "专业模式"})
        await old_plugin.initialize()
        first_wrapper = ctx.send_message
        self.assertIsNot(first_wrapper, original)

        await old_plugin.terminate()
        self.assertIs(ctx.send_message, original)

        new_plugin = MessageSplitterPlugin(ctx, {"config_mode": "进阶模式"})
        await new_plugin.initialize()
        self.assertIsNot(ctx.send_message, first_wrapper)

        # 迟到的旧实例 terminate 不应覆盖新实例
        await old_plugin.terminate()
        chain = MessageChain(chain=[Plain("测试消息")])
        with patch("splitter.proactive.handle_proactive_send", new_callable=AsyncMock) as mock_handle:
            mock_handle.return_value = True
            self.assertTrue(await ctx.send_message("test:FriendMessage:1", chain))
            mock_handle.assert_awaited_once_with(new_plugin, "test:FriendMessage:1", chain)

        await new_plugin.terminate()
        disabled_plugin = MessageSplitterPlugin(
            ctx,
            {
                "config_mode": "简易模式",
                "simple_settings": {"enable_proactive_split_simple": False},
            },
        )
        await disabled_plugin.initialize()
        self.assertIs(ctx.send_message, original)

    async def test_hot_reload_with_outer_wrapper_preserves_chain_and_disables_safely(self):
        original = AsyncMock(return_value="orig_ok")
        ctx = SimpleNamespace(send_message=original)

        old_plugin = MessageSplitterPlugin(ctx, {"config_mode": "专业模式"})
        await old_plugin.initialize()

        outer_called = []

        async def other_plugin_wrapper(session, message_chain):
            outer_called.append(session)
            return await ctx._splitter_send_wrapper(session, message_chain)

        # 模拟其他插件在 splitter 之后又包了一层
        ctx.send_message = other_plugin_wrapper
        await old_plugin.terminate()

        # 外层仍在，不能强行还原 ctx.send_message，但本层 owner 已清空，直接透传 original
        self.assertIs(ctx.send_message, other_plugin_wrapper)
        chain = MessageChain(chain=[Plain("测试透传")])
        res = await ctx.send_message("test:FriendMessage:2", chain)
        self.assertEqual(res, "orig_ok")
        self.assertEqual(outer_called, ["test:FriendMessage:2"])
        original.assert_awaited_once_with("test:FriendMessage:2", chain)

        # 新实例热重载时能重新接管 _splitter_send_owner
        new_plugin = MessageSplitterPlugin(ctx, {"config_mode": "专业模式"})
        await new_plugin.initialize()
        self.assertIs(ctx._splitter_send_owner, new_plugin)


if __name__ == "__main__":
    unittest.main()
