# splitter/proactive.py
# 主动发送拦截：monkey-patch Context.send_message，构造合成事件与结果
from copy import copy
from typing import TYPE_CHECKING

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain

if TYPE_CHECKING:
    pass


def _passthrough(message_chain, final):
    if not final:
        return True  # cleaned away; no original send
    if len(final) == len(message_chain.chain) and all(a is b for a, b in zip(final, message_chain.chain)):
        return False  # unchanged; keep the original envelope
    out = copy(message_chain)  # preserve Markdown/T2I/type and adapter metadata
    out.chain = final
    return out


def install_send_message_patch(plugin) -> None:
    """劫持 Context.send_message，对主动发送的消息执行分段。

    用 _splitter_original_send_message 保存原始实现，避免重复 patch。
    通过 _splitter_send_owner 指向当前生效的插件实例，支持热重载后切换配置。
    通过 ContextVar 在分段内部回调原始 send_message 时设置 inhibiting 标记，
    防止形成无限递归。
    """
    ctx = plugin.context
    if getattr(ctx, "_splitter_send_wrapper", None) is not None:
        ctx._splitter_send_owner = plugin
        return
    if getattr(ctx, "_splitter_send_patched", False):
        # 旧版（无 _splitter_send_wrapper）会在闭包中直接捕获旧插件实例；
        # 仅当其仍位于最外层时替换，避免破坏其他插件之后套上的 wrapper。
        current = ctx.send_message
        if (
            getattr(current, "__module__", None) != __name__
            or getattr(current, "__qualname__", None)
            != "install_send_message_patch.<locals>.patched_send_message"
        ):
            logger.warning("[Splitter] 检测到旧版主动分段拦截器，请重启 AstrBot 以应用新配置")
            return
        original = ctx._splitter_original_send_message
    else:
        original = ctx.send_message
    ctx._splitter_original_send_message = original
    ctx._splitter_send_owner = plugin

    async def patched_send_message(session, message_chain):
        owner = None
        if getattr(ctx, "_splitter_send_wrapper", None) is patched_send_message:
            owner = getattr(ctx, "_splitter_send_owner", None)
        if owner is None or owner._proactive_inhibit.get():
            return await original(session, message_chain)
        # handle_proactive_send owns all safe pre-delivery fallbacks. Errors
        # that escape it must not cause the original unclean message to replay.
        handled = await handle_proactive_send(owner, session, message_chain)
        if handled is True:
            return True
        if handled is not False:
            message_chain = handled
        return await original(session, message_chain)

    ctx._splitter_send_wrapper = patched_send_message
    ctx._splitter_send_patched = True
    ctx.send_message = patched_send_message
    logger.info("[Splitter] 已劫持 Context.send_message，启用主动发送分段")


def uninstall_send_message_patch(plugin) -> None:
    """重载或卸载时解除旧实例绑定；若外层还有其他拦截器则仅停用本层。"""
    ctx = plugin.context
    if getattr(ctx, "_splitter_send_owner", None) is not plugin:
        return
    ctx._splitter_send_owner = None
    wrapper = getattr(ctx, "_splitter_send_wrapper", None)
    if wrapper is not None and getattr(ctx, "send_message", None) is wrapper:
        ctx.send_message = ctx._splitter_original_send_message
        for attr in ("_splitter_send_wrapper", "_splitter_send_patched", "_splitter_original_send_message"):
            if hasattr(ctx, attr):
                delattr(ctx, attr)


async def handle_proactive_send(plugin, session, message_chain):
    """True=consumed, False=unchanged passthrough, otherwise pass the cleaned envelope."""
    if message_chain is None:
        return False
    chain = getattr(message_chain, "chain", None)
    if not chain:
        return False

    umo = str(session)
    blacklist = plugin._get_cfg("conversation_blacklist", [])
    whitelist = plugin._get_cfg("conversation_whitelist", [])
    if umo in blacklist:
        return False
    if whitelist and umo not in whitelist:
        return False
    is_group = ":GroupMessage:" in umo
    if not plugin._get_cfg("enable_group_split", True) and is_group:
        return False

    split_scope = plugin._get_cfg("split_scope", "llm_only")
    if split_scope == "llm_only":
        return False

    prepared = plugin._prepare_output(chain)
    if not prepared.should_split:
        return _passthrough(message_chain, prepared.unsplit())

    try:
        syn_event = build_synthetic_event(session)
        if syn_event is not None:
            syn_result = build_synthetic_result(message_chain)
            lock = plugin._get_processing_lock(plugin._get_conversation_key(syn_event))
    except Exception:
        logger.warning("[Splitter] 主动分段准备失败，转为清洗后整条发送", exc_info=True)
        syn_event = None
    if syn_event is None:
        return _passthrough(message_chain, prepared.unsplit())
    # Once the dispatcher owns this response, it alone decides whether a
    # pre-delivery fallback is safe. Never retry the original on its errors.
    async with lock:
        await plugin._do_split_and_send(syn_event, syn_result, is_proactive=True, prepared=prepared)
    if syn_result.chain:
        return _passthrough(message_chain, syn_result.chain)
    return True


def build_synthetic_event(session) -> "AstrMessageEvent | None":
    """根据 session 构造一个最小可用的合成 AstrMessageEvent。

    使用 __new__ 创建实例后，手动初始化 _do_split_and_send 实际访问的属性。
    注意：必须直接给 self.session 赋值 MessageSession 实例，
    不能使用 self.session_id 属性（其 setter 依赖 self.session，
    在未初始化时会抛 AttributeError）。
    """
    try:
        from astrbot.core.platform.astrbot_message import AstrBotMessage
        from astrbot.core.platform.message_session import MessageSesion
        from astrbot.core.platform.astr_message_event import AstrMessageEvent
        from astrbot.core.platform.message_type import MessageType

        if isinstance(session, str):
            ses = MessageSesion.from_str(session)
        else:
            ses = session

        msg = AstrBotMessage()
        msg.session_id = ses.session_id
        msg.message_id = ""
        msg.message_str = ""
        msg.message = []
        msg.sender = None
        msg.self_id = ""
        msg.type = ses.message_type if isinstance(ses.message_type, MessageType) else MessageType.FRIEND_MESSAGE
        if msg.type and "GROUP" in getattr(msg.type, "value", "").upper():
            msg.group_id = ses.session_id

        class _FakeMeta:
            def __init__(self, pid):
                self.id = pid
                self.name = pid
                self.display_name = pid
                self.description = ""
                self.adapter_display_name = pid
                self.support_streaming_message = False
                self.support_proactive_message = True

        ev = AstrMessageEvent.__new__(AstrMessageEvent)
        ev.message_str = ""
        ev.message_obj = msg
        ev.platform_meta = _FakeMeta(ses.platform_id)
        ev.session = ses
        ev.platform = ev.platform_meta
        ev._result = None
        ev._extras = {}
        ev._has_send_oper = False
        ev._force_stopped = False
        ev.plugins_name = None
        # 标记为合成事件：没有真实的用户消息，不能走 event.send() 被动回复
        ev._splitter_synthetic = True
        return ev
    except Exception:
        logger.error("[Splitter] 构造合成事件失败", exc_info=True)
        return None


def build_synthetic_result(message_chain):
    """将主动发送的 MessageChain 包装为 MessageEventResult，以复用分段逻辑。"""
    from astrbot.api.event import MessageEventResult
    from astrbot.core.message.message_event_result import ResultContentType

    result = MessageEventResult()
    result.chain = list(getattr(message_chain, "chain", []) or [])
    result.use_t2i_ = getattr(message_chain, "use_t2i_", None)
    result.use_markdown_ = getattr(message_chain, "use_markdown_", None)
    result.type = getattr(message_chain, "type", None)
    result.result_content_type = ResultContentType.GENERAL_RESULT
    return result
