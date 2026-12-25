"""Delivery contract, through the real decorator and patched Context, with in-memory transport."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot.api.event import MessageChain, MessageEventResult
from astrbot.api.message_components import At, Image, Plain
from main import MessageSplitterPlugin
from splitter import cleaning


SESSION = "qa:FriendMessage:1"


def envelope(parts):
    return MessageChain(chain=parts, use_markdown_=True, use_t2i_=False, type="qa")


def texts(chain):
    return [c.text for c in chain if isinstance(c, Plain)]


class CleaningRoutes(unittest.IsolatedAsyncioTestCase):
    def plugin(self, **extra):
        self.sends = []
        async def receive(session, chain):
            self.sends.append((session, chain))
            return "transport receipt"
        self.ctx = SimpleNamespace(send_message=receive)
        cfg = dict(config_mode="专业模式", split_scope="all", enable_reply=False,
                   enable_tts_for_segments=False, delay_strategy="fixed", fixed_delay=0)
        return MessageSplitterPlugin(self.ctx, dict(cfg, **extra))

    def event(self, parts, session=SESSION, group=""):
        result = MessageEventResult(chain=parts, use_markdown_=True, type="qa")
        event = SimpleNamespace(unified_msg_origin=session,
                                message_obj=SimpleNamespace(message_id="", group_id=group),
                                get_result=lambda: result)
        return event, result

    async def test_both_routes_remove_suffix_and_keep_transport_contract(self):
        plugin = self.plugin(max_length_to_disable=2,
                             replace_rules=[{"find": "X", "replace": "XX"}],
                             clean_after_regex=r"\[gateway\]$")
        event, result = self.event([Plain("Xtest[gateway]")])
        await plugin.on_decorating_result(event)
        await plugin.on_decorating_result(event)  # decorator re-entry on same result
        self.assertEqual(texts(result.chain), ["XXtest"])
        self.assertEqual(self.sends, [])
        self.assertEqual((result.use_markdown_, result.type), (True, "qa"))

        await plugin.initialize()
        source = envelope([Plain("Xtest[gateway]")])
        self.assertEqual(await self.ctx.send_message(SESSION, source), "transport receipt")
        self.assertEqual(len(self.sends), 1)
        _, outgoing = self.sends[0]
        self.assertEqual(texts(outgoing.chain), ["XXtest"])
        self.assertEqual((outgoing.use_markdown_, outgoing.use_t2i_, outgoing.type), (True, False, "qa"))
        self.assertEqual(texts(source.chain), ["Xtest[gateway]"])

    async def test_rules_invoked_once_in_order_split_and_unsplit(self):
        for limit, expected in [(3, ["XX。XX"]), (0, ["XX。", "XX"])]:
            with self.subTest(limit=limit):
                plugin = self.plugin(max_length_to_disable=limit,
                    replace_rules=[{"find": "X", "replace": "XX"}],
                    clean_before_regex=r"~", clean_after_regex=r"#$")
                event, result = self.event([Plain("X。X~#")])
                calls = []
                def probe(label, fn):
                    def step(value):
                        calls.append((label, value))
                        return fn(value)
                    return step
                compile_remover, replace = cleaning._compile_remover, cleaning._replacement
                with patch.object(cleaning, "_replacement", side_effect=lambda rules: probe("replace", replace(rules))), \
                     patch.object(cleaning, "_compile_remover", side_effect=lambda val, key, warn: probe(key, compile_remover(val, key, warn))):
                    await plugin.on_decorating_result(event)
                    await plugin.on_decorating_result(event)
                posts = ["XX。XX#"] if limit else ["XX。", "XX#"]
                self.assertEqual(calls, [("replace", "X。X~#"), ("clean_before_regex", "XX。XX~#")] +
                                 [("clean_after_regex", s) for s in posts])
                actual = ["".join(texts(mc.chain)) for _, mc in self.sends] + ["".join(texts(result.chain))]
                self.assertEqual(actual, expected)

    async def test_thresholds_use_cleaned_text_equality_splits(self):
        import main
        for text, rules, expected, should_split in [
            ("A。B~~~", [], "A。B", True),  # raw > max, cleaned == both limits
            ("A。~~~", [], "A。", False),   # cleaned < min
            ("X。", [{"find": "X", "replace": "xxx"}], "xxx。", False),  # grows > max
        ]:
            for mode in ("passive", "proactive"):
                with self.subTest(text=text, mode=mode):
                    plugin = self.plugin(max_length_no_split=3, max_length_to_disable=3,
                                         clean_before_regex=r"~+", replace_rules=rules)
                    with patch.object(main, "split_chain_smart", wraps=main.split_chain_smart) as split:
                        if mode == "passive":
                            event, res = self.event([Plain(text)])
                            await plugin.on_decorating_result(event)
                            chains = [mc.chain for _, mc in self.sends] + [res.chain]
                        else:
                            await plugin.initialize()
                            await self.ctx.send_message(SESSION, envelope([Plain(text)]))
                            chains = [mc.chain for _, mc in self.sends]
                    self.assertEqual(split.call_count, int(should_split))
                    self.assertEqual("".join("".join(texts(chain)) for chain in chains), expected)

    async def test_after_regex_stays_per_segment(self):
        plugin = self.plugin(clean_after_regex=r"。$")
        event, res = self.event([Plain("甲。乙。")])
        await plugin.on_decorating_result(event)
        self.assertEqual([texts(mc.chain) for _, mc in self.sends] + [texts(res.chain)], [["甲"], ["乙"]])

    async def test_passthrough_threshold_keeps_media_order_whitespace_and_zwsp(self):
        plugin = self.plugin(max_length_to_disable=2, clean_after_regex=r"\[g\]$")
        img, mention = Image(file="fixture"), At(qq="7")
        before = Plain("  A\u200b B\n"); after = Plain("C[g]")
        event, res = self.event([before, img, mention, after])
        await plugin.on_decorating_result(event)
        self.assertEqual(texts(res.chain), ["  A\u200b B\n", "C"])
        self.assertIs(res.chain[1], img); self.assertIs(res.chain[2], mention)
        self.assertEqual(after.text, "C[g]")
        # No matching across an intervening media element.
        event2, res2 = self.event([Plain("[g"), img, Plain("]")])
        await plugin.on_decorating_result(event2)
        self.assertEqual(texts(res2.chain), ["[g", "]"])

    async def test_fully_removed_no_empty_send(self):
        for threshold in (0, 2):
            with self.subTest(threshold=threshold):
                plugin = self.plugin(max_length_to_disable=threshold, clean_after_regex=r"\[gateway\]$")
                event, res = self.event([Plain(" \t[gateway]")])
                await plugin.on_decorating_result(event)
                self.assertEqual(res.chain, [])
                await plugin.initialize()
                self.assertIs(await self.ctx.send_message(SESSION, envelope([Plain(" \t[gateway]")])), True)
                self.assertEqual(self.sends, [])

    async def test_no_rules_passthrough_and_filters(self):
        for opts, grp, session in [
            ({"max_length_to_disable": 1}, "", SESSION),
            ({"conversation_blacklist": [SESSION]}, "", SESSION),
            ({"conversation_whitelist": ["other"]}, "", SESSION),
            ({"enable_group_split": False}, "1", "qa:GroupMessage:1"),
            ({"split_scope": "llm_only"}, "", SESSION),
        ]:
            with self.subTest(opts=opts):
                plugin = self.plugin(**(opts if "max_length_to_disable" in opts else
                                        dict(opts, clean_after_regex=r"\[g\]$")))
                event, res = self.event([Plain("test[g]")], session=session, group=grp)
                await plugin.on_decorating_result(event)
                self.assertEqual(texts(res.chain), ["test[g]"])
                await plugin.initialize()
                source = envelope([Plain("test[g]")])
                self.assertEqual(await self.ctx.send_message(session, source), "transport receipt")
                self.assertEqual(len(self.sends), 1)
                self.assertIs(self.sends[0][1], source)

    async def test_simple_disable_and_advanced_list_cleaning(self):
        plugin = self.plugin(config_mode="简易模式", simple_settings={"enable_split":False, "remove_texts_simple":["tail"]})
        event, res = self.event([Plain("atail")])
        await plugin.on_decorating_result(event)
        self.assertEqual(texts(res.chain), ["atail"])
        plugin = self.plugin(config_mode="进阶模式", adv_basic_settings={"max_length_to_disable_adv":1, "split_scope_adv":"全部输出"},
                             adv_clean_settings={"replace_rules_adv":[{"find":"x","replace":"xx"}],
                             "clean_before_items_adv":["~"],"clean_after_items_adv":["[g]"]})
        event, res = self.event([Plain("x~[g]")])
        await plugin.on_decorating_result(event)
        self.assertEqual(texts(res.chain), ["xx"])

    async def test_proactive_disabled_and_inhibited(self):
        p = self.plugin(enable_proactive_split=False, clean_after_regex=r"\[g\]$")
        source = envelope([Plain("hello[g]")])
        orig = self.ctx.send_message
        await p.initialize()
        self.assertIs(self.ctx.send_message, orig)
        p = self.plugin(clean_after_regex=r"\[g\]$")
        await p.initialize()
        token = p._proactive_inhibit.set(True)
        try:
            self.assertEqual(await self.ctx.send_message(SESSION, source), "transport receipt")
        finally:
            p._proactive_inhibit.reset(token)
        self.assertIs(self.sends[0][1], source)

    async def test_invalid_before_rule_keeps_valid_suffix_cleanup(self):
        p = self.plugin(max_length_to_disable=2, clean_before_regex="[", clean_after_regex=r"\[g\]$")
        event, res = self.event([Plain("test[g]")])
        with patch("main.logger.warning") as warn:
            await p.on_decorating_result(event)
        self.assertEqual(texts(res.chain), ["test"])
        warn.assert_called_once()
        self.assertNotIn("test[g]", str(warn.call_args))

    async def test_invalid_split_regex_falls_back_once_on_both_routes(self):
        p = self.plugin(split_regex="[", clean_after_regex=r"\[g\]$", replace_rules=[{"find":"x","replace":"xx"}])
        event, res = self.event([Plain("xA。B[g]")])
        await p.on_decorating_result(event)
        self.assertEqual(texts(res.chain), ["xxA。B"])
        await p.initialize()
        self.assertEqual(await self.ctx.send_message(SESSION, envelope([Plain("xA。B[g]")])), "transport receipt")
        self.assertEqual([texts(mc.chain) for _,mc in self.sends], [["xxA。B"]])

    async def test_synthetic_event_failure_clean_fallback_and_propagate_transport_error(self):
        p = self.plugin(clean_after_regex=r"\[g\]$", replace_rules=[{"find":"x","replace":"xx"}])
        await p.initialize()
        with patch("splitter.proactive.build_synthetic_event", return_value=None) as syn:
            self.assertEqual(await self.ctx.send_message(SESSION, envelope([Plain("x[g]")])), "transport receipt")
            syn.assert_called_once()
        self.assertEqual([texts(mc.chain) for _,mc in self.sends], [["xx"]])
        self.ctx._splitter_original_send_message = AsyncMock(side_effect=RuntimeError("transport uncertain"))
        with self.assertRaisesRegex(RuntimeError, "transport uncertain"):
            await self.ctx.send_message(SESSION, envelope([Plain("x[g]")]))
        self.assertEqual(self.ctx._splitter_original_send_message.await_count, 1)
        self.assertEqual(len(self.sends), 1)  # no replay of raw text by wrapper

    async def test_concurrent_same_result_and_new_results(self):
        p = self.plugin(clean_after_regex=r"\[g\]$", replace_rules=[{"find":"x","replace":"xx"}])
        event, res = self.event([Plain("x[g]")])
        lock = p._get_processing_lock(SESSION)
        await lock.acquire()
        tasks = [asyncio.create_task(p.on_decorating_result(event)) for _ in range(2)]
        await asyncio.sleep(0)
        lock.release()
        await asyncio.gather(*tasks)
        self.assertEqual(texts(res.chain), ["xx"])
        _, res2 = self.event([Plain("x[g]")])
        event.get_result = lambda: res2
        await p.on_decorating_result(event)
        self.assertEqual(texts(res2.chain), ["xx"])

    def sdk_event(self, parts, session=SESSION, qq=False):
        event, result = self.event(parts, session=session, group="1" if qq else "")
        extras = {}
        event.get_extra = lambda key, default=None: extras.get(key, default)
        event.set_extra = lambda key, value: extras.__setitem__(key, value)
        event.get_platform_name = lambda: "qq_official" if qq else "qa"
        event.get_sender_name = event.get_sender_id = lambda: "fixture"
        event._outline_chain = lambda chain: "synthetic"
        event.is_stopped = lambda: False
        event.clear_result = lambda: None
        if qq:
            event.message_obj.raw_message = type("GroupMessage", (), {})()
        return event, result

    async def framework_respond(self, event):
        from astrbot.core.pipeline.respond.stage import RespondStage
        stage = RespondStage()
        stage.enable_seg = False
        stage.platform_settings = {}
        with patch("astrbot.core.pipeline.respond.stage.call_event_hook", new=AsyncMock(return_value=False)):
            await stage.process(event)

    async def test_voice_adapter_unknown_outcome_never_replays_framework_result(self):
        from astrbot.api.message_components import Record
        for qq in (False, True):
            for body, threshold, fail_at, expected in (
                ("body", 6, 1, [["body", "Record"]]),
                ("one。two", 0, 2, [["one。"], ["two", "Record"]]),
                ("body", 6, 0, [["body", "Record"]]),
                ("one。two", 0, 0, [["one。"], ["two", "Record"]]),
            ):
                with self.subTest(qq=qq, body=body, fail_at=fail_at):
                    p = self.plugin(max_length_to_disable=threshold, clean_before_regex=r"\[gateway\]$",
                                    other_media_strategy="嵌入", enable_smart_split=False, min_segment_length=0)
                    event, result = self.sdk_event([Plain(body+"[gateway]"), Record(file="fixture.wav")],
                                                   session="qq:GroupMessage:1" if qq else SESSION, qq=qq)
                    attempted = []
                    async def adapter(mc):
                        attempted.append([c.text if isinstance(c, Plain) else type(c).__name__ for c in mc.chain])
                        if len(attempted) == fail_at:
                            raise RuntimeError("adapter may already have sent")
                        return True
                    routes = []
                    async def event_send(mc):
                        routes.append("event")
                        return await adapter(mc)
                    async def context_send(session, mc):
                        routes.append("context")
                        return await adapter(mc)
                    event.send = event_send
                    self.ctx.send_message = context_send
                    # Real SDK decorate swallows a hook exception; then RespondStage sees result.
                    try:
                        await p.on_decorating_result(event)
                    except RuntimeError:
                        pass
                    self.assertEqual(attempted, expected)
                    self.assertEqual(result.chain, [])
                    await self.framework_respond(event)
                    self.assertEqual(attempted, expected)
                    self.assertEqual(routes, ["event" if qq else "context"]*len(expected))

    async def test_pre_delivery_failure_falls_back_cleaned_once_both_routes(self):
        for proactive in (False, True):
            with self.subTest(proactive=proactive):
                p = self.plugin(clean_before_regex=r"\[g\]$", replace_rules=[{"find":"x","replace":"xx"}])
                event, result = self.sdk_event([Plain("xA[g]")])
                event.send = lambda mc: self.ctx.send_message(SESSION, mc)
                with patch("main.split_chain_smart", side_effect=RuntimeError("preparation failed")):
                    if proactive:
                        await p.initialize()
                        await self.ctx.send_message(SESSION, envelope([Plain("xA[g]")]))
                    else:
                        # Match SDK's hook exception boundary.
                        try:
                            await p.on_decorating_result(event)
                        except RuntimeError:
                            pass
                        await self.framework_respond(event)
                self.assertEqual([texts(mc.chain) for _,mc in self.sends], [["xxA"]])

    async def test_preparation_uncertain_fails_closed(self):
        for proactive in (False, True):
            p = self.plugin(clean_after_regex=r"\[g\]$")
            event, result = self.sdk_event([Plain("body[g]")])
            event.send = lambda mc: self.ctx.send_message(SESSION, mc)
            with patch.object(p, "_prepare_output", side_effect=RuntimeError("prepare failed")):
                if proactive:
                    await p.initialize()
                    try:
                        await self.ctx.send_message(SESSION, envelope([Plain("body[g]")]))
                    except RuntimeError:
                        pass
                else:
                    try:
                        await p.on_decorating_result(event)
                    except RuntimeError:
                        pass
                    await self.framework_respond(event)
            self.assertEqual(self.sends, [])

    async def test_unicode_blank_after_clean_is_not_sent(self):
        for threshold in (0, 2):
            for blank in ("\u3000", "\u00a0\u200b", "\u202f"):
                with self.subTest(threshold=threshold, blank=repr(blank)):
                    p = self.plugin(max_length_to_disable=threshold, clean_after_regex=r"\[g\]$")
                    event, res = self.event([Plain(blank+"[g]")])
                    await p.on_decorating_result(event)
                    self.assertEqual(res.chain, [])
                    await p.initialize()
                    self.assertIs(await self.ctx.send_message(SESSION, envelope([Plain(blank+"[g]")])), True)
                    self.assertEqual(self.sends, [])

    async def test_real_sdk_tool_to_response_duplicate_boundary(self):
        try:
            from astrbot.core.astr_agent_runtime.tools.message_tools import SendMessageToUserTool
        except ImportError as e:
            self.skipTest(f"SDK send_message_to_user unavailable: {e}")
        # Original text equality only; do not guess equivalence by cleanup result.
        for mode, final_text, media, expected_count in (
            ("same", "abcdef[g]", False, 1),
            ("same_split", "a。b[g]", False, 2),
            ("similar", "abcdef", False, 2),
            ("collision", "abcdef[g]", False, 2),
            ("collision_split", "a。b[g]", False, 3),
            ("media", "abcdef[g]", True, 2),
            ("new_event", "abcdef[g]", False, 2),
            ("failed", "abcdef[g]", False, 1),
            ("caller_owned", "abcdef[g]", False, 1),
            ("other_session", "abcdef[g]", False, 2),
        ):
            with self.subTest(mode=mode):
                p = self.plugin(max_length_to_disable=0 if mode in ("same_split", "collision_split") else 2,
                                clean_after_regex=r"\[g\]$", enable_smart_split=False,
                                min_segment_length=0)
                event, initial = self.sdk_event([])
                payload = {"same_split":"a。b[g]", "collision":"abcdef", "collision_split":"b"}.get(mode, "abcdef[g]")
                trace = []
                async def adapter(session, mc):
                    if mode=="failed":
                        return False
                    trace.append(("tool", str(session), texts(mc.chain), [type(c).__name__ for c in mc.chain]))
                    return True
                self.ctx.send_message = adapter
                await p.initialize()
                sdk_ctx = SimpleNamespace(context=SimpleNamespace(event=event, context=self.ctx,
                                          send_to_user=mode!="caller_owned",
                                          _output_turn=SimpleNamespace(done=False,emit=lambda _: None)
                                          if mode=="caller_owned" else None))
                with patch("astrbot.core.astr_agent_runtime.tools.message_tools.get_agent_permissions",
                           return_value=SimpleNamespace(is_admin=True)):
                    status = await SendMessageToUserTool().call(
                        sdk_ctx, messages=[{"type":"plain","text":payload}],
                        session="qa:FriendMessage:2" if mode=="other_session" else SESSION)
                marker = event.get_extra("_send_message_to_user_current_session_plain_texts", [])
                if mode in ("failed", "caller_owned", "other_session"):
                    self.assertEqual(marker, [])
                else:
                    self.assertTrue(status.startswith("Message sent"))
                    self.assertEqual(marker, [payload])
                # Exact same event for normal duplicate; fresh event and other target separately.
                if mode=="new_event":
                    event, initial = self.sdk_event([])
                result = MessageEventResult(chain=[Plain(final_text)]+([Image(file="fixture")] if media else []))
                event.get_result = lambda: result
                async def respond(mc):
                    trace.append(("respond", event.unified_msg_origin, texts(mc.chain),
                                  [type(c).__name__ for c in mc.chain]))
                event.send = respond
                await p.on_decorating_result(event)
                await self.framework_respond(event)
                self.assertEqual(len(trace), expected_count, trace)
                self.assertFalse(any("[g]" in t for _,_,parts,_ in trace for t in parts), trace)
                if mode in ("collision", "collision_split"):
                    # SDK's original raw receipts are not erased. A fresh result
                    # restores normal membership, including tool appends.
                    receipts = event.get_extra("_send_message_to_user_current_session_plain_texts", [])
                    self.assertEqual(list(receipts), [payload])
                    receipts.append("another")
                    new_result = MessageEventResult(chain=[Plain(payload)])
                    event.get_result = lambda: new_result
                    self.assertIn(payload, receipts)
                    self.assertIn("another", receipts)
                    await p.on_decorating_result(event)
                    await self.framework_respond(event)
                    self.assertEqual(len(trace), expected_count)
                if media:
                    self.assertIn("Image", trace[-1][3])
                if mode in ("same","same_split"):
                    self.assertTrue(all(route=="tool" for route,*_ in trace), trace)

    async def test_proactive_partial_delivery_cannot_create_successful_tool_receipt(self):
        try:
            from astrbot.core.astr_agent_runtime.tools.message_tools import SendMessageToUserTool
        except ImportError as e:
            self.skipTest(f"SDK send_message_to_user unavailable: {e}")
        for fail_at, mode in ((1,"false"), (2,"false"), (1,"raise"), (2,"raise")):
            with self.subTest(fail_at=fail_at, mode=mode):
                p = self.plugin(clean_after_regex=r"\[g\]$", enable_smart_split=False, min_segment_length=0)
                event, _ = self.sdk_event([])
                attempts = []
                async def send(session, mc):
                    attempts.append(texts(mc.chain))
                    if len(attempts)==fail_at:
                        if mode=="raise":
                            raise RuntimeError("delivery uncertain")
                        return False
                    return True
                self.ctx.send_message = send
                await p.initialize()
                sdk_ctx = SimpleNamespace(context=SimpleNamespace(event=event, context=self.ctx,
                                                                  send_to_user=True, _output_turn=None))
                status = await SendMessageToUserTool().call(
                    sdk_ctx, messages=[{"type":"plain","text":"a。b。c[g]"}])
                self.assertTrue(status.startswith("error:"), status)
                self.assertEqual(event.get_extra("_send_message_to_user_current_session_plain_texts", []), [])
                self.assertEqual(attempts, [["a。"], ["b。"]][:fail_at])

    async def test_pre_and_post_delivery_tts_failure_and_cancel(self):
        for case in ("tts_before","tts_after","cancel_after"):
            p = self.plugin(clean_before_regex=r"\[g\]$", enable_smart_split=False, min_segment_length=0)
            event, res = self.sdk_event([Plain("one。two[g]") if case!="tts_before" else Plain("one[g]")])
            event.send = lambda mc: self.ctx.send_message(SESSION, mc)
            calls = 0
            async def tts(context,event,seg,enabled):
                nonlocal calls
                calls += 1
                if case=="tts_before" or calls==2:
                    if case=="cancel_after":
                        raise asyncio.CancelledError()
                    raise RuntimeError("tts setup failed")
                return seg
            with patch("main.process_tts_for_segment", side_effect=tts):
                try:
                    await p.on_decorating_result(event)
                except (RuntimeError, asyncio.CancelledError):
                    pass
                await self.framework_respond(event)
            self.assertEqual([texts(mc.chain) for _,mc in self.sends], [["one"]] if case=="tts_before" else [["one。"]])

    async def test_cancelled_wait_cannot_leave_raw_result_for_framework(self):
        p = self.plugin(clean_after_regex=r"\[g\]$")
        event, result = self.sdk_event([Plain("body[g]")])
        event.send = lambda mc: self.ctx.send_message(SESSION, mc)
        lock = p._get_processing_lock(SESSION)
        await lock.acquire()
        try:
            task = asyncio.create_task(p.on_decorating_result(event))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        finally:
            lock.release()
        await self.framework_respond(event)
        self.assertEqual(result.chain, [])
        self.assertEqual(self.sends, [])
