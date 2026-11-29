"""上游同步修复的回归测试。

覆盖三项与上游对齐的 bug 修复：

1. 合并转发占位号 ``1094950020`` 不能再被当成真实作者；
2. 跨会话合并转发必须走 Host 的 ``send.forward``，否则目标会话不落库；
3. 通知事件涉及黑名单用户时必须丢弃（发起者/操作者/目标任一命中）。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Dict, List, Mapping, Optional

import pytest

from snowluma_reverse.filters import QQNoticeFilter
from snowluma_reverse.protocol.inbound.segments import (
    FORWARD_PLACEHOLDER_USER_IDS,
    normalize_forward_author_id,
)


# ---------------------------------------------------------------------------
# 1. 合并转发占位号
# ---------------------------------------------------------------------------


def test_placeholder_set_contains_qq_forward_placeholder():
    assert "1094950020" in FORWARD_PLACEHOLDER_USER_IDS


@pytest.mark.parametrize("value", ["1094950020", 1094950020, " 1094950020 ", ""])
def test_placeholder_author_is_dropped(value: Any):
    """占位号、空值一律返回 None，让 Host 只保留昵称与正文。"""
    assert normalize_forward_author_id(value) is None


@pytest.mark.parametrize("value", ["123456789", 123456789, " 987654321 "])
def test_real_author_id_is_kept(value: Any):
    assert normalize_forward_author_id(value) in {"123456789", "987654321"}


def test_placeholder_does_not_swallow_other_authors():
    """同一份转发里不同作者各自保留身份，不被占位号合并成一人。"""
    raw_ids = ["1094950020", "111111", "1094950020", "222222"]
    normalized = [normalize_forward_author_id(item) for item in raw_ids]
    assert normalized == [None, "111111", None, "222222"]


# ---------------------------------------------------------------------------
# 3. 通知黑名单
# ---------------------------------------------------------------------------


def _notice_config(**overrides: Any) -> Any:
    base = dict(
        enabled=True,
        enable_poke=True,
        enable_group_name=False,
        forward_input_status=False,
        enable_friend_recall=True,
        enable_group_recall=True,
        enable_group_ban=True,
        enable_group_msg_emoji_like=True,
        enable_group_upload=True,
        enable_group_increase=True,
        enable_group_decrease=True,
        enable_group_admin=True,
        enable_essence=True,
        enable_friend_add=True,
        enable_group_card=True,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _filter_config(ban_user_id: Optional[List[str]] = None) -> Any:
    return SimpleNamespace(ban_user_id=ban_user_id or [])


def _logger() -> Any:
    return SimpleNamespace(
        debug=lambda *a, **k: None,
        info=lambda *a, **k: None,
        warning=lambda *a, **k: None,
    )


def test_notice_allowed_without_blacklist():
    filter_ = QQNoticeFilter(_logger())
    payload = {"notice_type": "notify", "sub_type": "poke", "user_id": "123"}
    assert filter_.is_notice_event_allowed(
        "notify", "poke", _notice_config(), payload, _filter_config()
    )


@pytest.mark.parametrize("field", ["user_id", "operator_id", "target_id", "sender_id", "sub_id"])
def test_notice_blocked_for_blacklisted_participant(field: str):
    """通知的任一参与者命中黑名单都丢弃。"""
    filter_ = QQNoticeFilter(_logger())
    payload = {"notice_type": "notify", "sub_type": "poke", field: "999"}
    assert not filter_.is_notice_event_allowed(
        "notify", "poke", _notice_config(), payload, _filter_config(["999"])
    )


def test_notice_blocked_when_target_is_blacklisted_but_sender_is_not():
    filter_ = QQNoticeFilter(_logger())
    payload = {
        "notice_type": "notice",
        "sub_type": "poke",
        "user_id": "111",
        "target_id": "999",
    }
    assert not filter_.is_notice_event_allowed(
        "notice", "poke", _notice_config(), payload, _filter_config(["999"])
    )


def test_notice_blacklist_does_not_block_unrelated_users():
    filter_ = QQNoticeFilter(_logger())
    payload = {"notice_type": "notify", "sub_type": "poke", "user_id": "123"}
    assert filter_.is_notice_event_allowed(
        "notify", "poke", _notice_config(), payload, _filter_config(["999"])
    )


def test_notice_type_switch_still_wins():
    """事件类型没启用时，即使不涉及黑名单也要丢。"""
    filter_ = QQNoticeFilter(_logger())
    payload = {"notice_type": "notify", "sub_type": "poke", "user_id": "123"}
    assert not filter_.is_notice_event_allowed(
        "notify", "poke", _notice_config(enable_poke=False), payload, _filter_config()
    )


def test_notice_legacy_call_without_payload_still_works():
    """旧的 3 参数调用必须继续可用（不传 payload 就跳过黑名单检查）。"""
    filter_ = QQNoticeFilter(_logger())
    assert filter_.is_notice_event_allowed("notify", "poke", _notice_config())


def test_notice_blacklist_ignores_blank_entries():
    filter_ = QQNoticeFilter(_logger())
    payload = {"notice_type": "notify", "sub_type": "poke", "user_id": "123"}
    assert filter_.is_notice_event_allowed(
        "notify", "poke", _notice_config(), payload, _filter_config(["  ", ""])
    )


# ---------------------------------------------------------------------------
# 2. 跨会话合并转发必须走 Host send.forward
# ---------------------------------------------------------------------------


class _StubLogger:
    def info(self, *a: Any, **k: Any) -> None:
        pass

    def warning(self, *a: Any, **k: Any) -> None:
        pass

    def debug(self, *a: Any, **k: Any) -> None:
        pass


class _StubSend:
    def __init__(self) -> None:
        self.forward_calls: List[Dict[str, Any]] = []
        self.result: Any = True

    async def forward(self, messages: Any, stream_id: str, **kwargs: Any) -> Any:
        self.forward_calls.append(
            {"messages": messages, "stream_id": stream_id, "kwargs": kwargs}
        )
        return self.result


class _StubChat:
    def __init__(self, stream_id: str = "stream-target") -> None:
        self.open_calls: List[Dict[str, Any]] = []
        self.stream_id = stream_id

    async def open_session(self, **kwargs: Any) -> Any:
        self.open_calls.append(kwargs)
        return {"success": True, "stream_id": self.stream_id}


class _StubActionService:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    async def call_action(self, name: str, params: Any) -> Any:
        self.calls.append({"name": name, "params": params})
        return None


class _StubRuntimeBundle:
    def __init__(self) -> None:
        self.runtime_state = SimpleNamespace(account_id="10001")
        self.action_service = _StubActionService()
        self.outbound_codec = SimpleNamespace(
            build_outbound_actions=lambda *a, **k: (_ for _ in ()).throw(
                AssertionError("不应再走底层 outbound_codec")
            )
        )


class _ForwardHarness:
    """只提供 tool_forward_messages 需要的依赖。"""

    def __init__(self, stream_id: str = "stream-target") -> None:
        self.ctx = SimpleNamespace(
            logger=_StubLogger(),
            send=_StubSend(),
            chat=_StubChat(stream_id),
            message=SimpleNamespace(),
        )
        self.bundle = _StubRuntimeBundle()

    def _require_runtime_bundle(self) -> Any:
        return self.bundle

    def _load_settings(self) -> Any:
        return SimpleNamespace(server=SimpleNamespace(connection_id="conn-1"))

    def _normalize_message_id(self, value: Any, field: str = "message_id") -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError(f"{field} 不能为空")
        return text


def _build_forward_tool():
    from snowluma_reverse.tools import QQLlmToolsMixin

    harness = _ForwardHarness()
    bound = QQLlmToolsMixin.tool_forward_messages.__get__(harness, type(harness))
    return harness, bound


def test_forward_uses_host_send_api_with_storage_and_history_sync():
    """跨会话转发必须带 storage_message 与 sync_to_maisaka_history。"""
    harness, bound = _build_forward_tool()

    async def _get_by_id(*a: Any, **k: Any) -> Any:
        return {
            "message_info": {"user_info": {"user_id": "111", "user_nickname": "小林"}},
            "raw_message": [{"type": "text", "data": "明天见"}],
        }

    harness.ctx.message.get_by_id = _get_by_id

    result = asyncio.run(
        bound(message_ids=["m1"], target_group_id="555", target_user_id="")
    )

    assert result["success"] is True, result
    # 只允许走 Host send.forward，底层 action 不应被直接调用
    assert harness.bundle.action_service.calls == []
    assert len(harness.ctx.send.forward_calls) == 1
    call = harness.ctx.send.forward_calls[0]
    assert call["stream_id"] == "stream-target"
    assert call["kwargs"]["storage_message"] is True
    assert call["kwargs"]["sync_to_maisaka_history"] is True


def test_forward_opens_target_session_with_connection_scope():
    harness, bound = _build_forward_tool()

    async def _get_by_id(*a: Any, **k: Any) -> Any:
        return {
            "message_info": {"user_info": {"user_id": "111", "user_nickname": "小林"}},
            "raw_message": [{"type": "text", "data": "hi"}],
        }

    harness.ctx.message.get_by_id = _get_by_id
    asyncio.run(bound(message_ids=["m1"], target_group_id="555", target_user_id=""))

    assert len(harness.ctx.chat.open_calls) == 1
    open_call = harness.ctx.chat.open_calls[0]
    assert open_call["chat_type"] == "group"
    assert open_call["group_id"] == "555"
    assert open_call["account_id"] == "10001"
    assert open_call["scope"] == "conn-1"


def test_forward_payload_uses_host_expected_node_fields():
    """Host 认 {user_id, nickname, content}，不能传 user_nickname。"""
    harness, bound = _build_forward_tool()

    async def _get_by_id(*a: Any, **k: Any) -> Any:
        return {
            "message_info": {"user_info": {"user_id": "111", "user_nickname": "小林"}},
            "raw_message": [{"type": "text", "data": "hi"}],
        }

    harness.ctx.message.get_by_id = _get_by_id
    asyncio.run(bound(message_ids=["m1"], target_group_id="555", target_user_id=""))

    nodes = harness.ctx.send.forward_calls[0]["messages"]
    assert len(nodes) == 1
    assert nodes[0]["user_id"] == "111"
    assert nodes[0]["nickname"] == "小林"
    assert nodes[0]["content"] == [{"type": "text", "data": "hi"}]
    assert "user_nickname" not in nodes[0]


def test_forward_private_target_uses_private_chat_type():
    harness, bound = _build_forward_tool()

    async def _get_by_id(*a: Any, **k: Any) -> Any:
        return {
            "message_info": {"user_info": {"user_id": "111", "user_nickname": "小林"}},
            "raw_message": [{"type": "text", "data": "hi"}],
        }

    harness.ctx.message.get_by_id = _get_by_id
    asyncio.run(bound(message_ids=["m1"], target_group_id="", target_user_id="777"))

    open_call = harness.ctx.chat.open_calls[0]
    assert open_call["chat_type"] == "private"
    assert open_call["user_id"] == "777"


def test_forward_fails_when_account_id_missing():
    harness, bound = _build_forward_tool()
    harness.bundle.runtime_state.account_id = None

    async def _get_by_id(*a: Any, **k: Any) -> Any:
        return {
            "message_info": {"user_info": {"user_id": "111", "user_nickname": "小林"}},
            "raw_message": [{"type": "text", "data": "hi"}],
        }

    harness.ctx.message.get_by_id = _get_by_id
    result = asyncio.run(bound(message_ids=["m1"], target_group_id="555", target_user_id=""))

    assert result["success"] is False
    assert "机器人身份" in result["error"]
    assert harness.ctx.send.forward_calls == []


def test_forward_fails_when_open_session_returns_error():
    harness, bound = _build_forward_tool()

    async def _get_by_id(*a: Any, **k: Any) -> Any:
        return {
            "message_info": {"user_info": {"user_id": "111", "user_nickname": "小林"}},
            "raw_message": [{"type": "text", "data": "hi"}],
        }

    async def _bad_open(**kwargs: Any) -> Any:
        return {"success": False, "error": "群不存在"}

    harness.ctx.message.get_by_id = _get_by_id
    harness.ctx.chat.open_session = _bad_open

    result = asyncio.run(bound(message_ids=["m1"], target_group_id="555", target_user_id=""))
    assert result["success"] is False
    assert "群不存在" in result["error"]


def test_forward_reports_host_send_failure():
    harness, bound = _build_forward_tool()
    harness.ctx.send.result = {"success": False, "error": "被风控"}

    async def _get_by_id(*a: Any, **k: Any) -> Any:
        return {
            "message_info": {"user_info": {"user_id": "111", "user_nickname": "小林"}},
            "raw_message": [{"type": "text", "data": "hi"}],
        }

    harness.ctx.message.get_by_id = _get_by_id
    result = asyncio.run(bound(message_ids=["m1"], target_group_id="555", target_user_id=""))

    assert result["success"] is False
    assert "风控" in result["error"]


# ---------------------------------------------------------------------------
# 4. 私聊 poke 回声必须按 sender_id 判断（对齐上游 issue #32）
# ---------------------------------------------------------------------------

_SELF_ID = "10001"


async def _resolve_display(group_id: str, user_id: str, default: str) -> str:
    return f"N{user_id}"


def _render_poke(payload: Dict[str, Any], group_id: str = "") -> str:
    from snowluma_reverse.protocol.notice.renderer import QQNoticeTextRenderer

    renderer = QQNoticeTextRenderer()
    return asyncio.run(
        renderer._build_poke_notice_text(
            payload, _resolve_display, group_id, _SELF_ID
        )
    )


def test_private_poke_echo_from_self_is_dropped():
    """机器人自己戳好友后回灌的回声必须丢弃，否则会自激刷戳。"""
    text = _render_poke(
        {
            "notice_type": "notify",
            "sub_type": "poke",
            "user_id": "20002",       # 私聊里恒等于对端
            "sender_id": _SELF_ID,    # 真正发起者是机器人自己
            "target_id": "20002",
        }
    )
    assert text == ""


def test_private_poke_from_friend_is_kept():
    """好友真的戳机器人时必须保留，不能被误判成自己。"""
    text = _render_poke(
        {
            "notice_type": "notify",
            "sub_type": "poke",
            "user_id": "20002",
            "sender_id": "20002",
            "target_id": _SELF_ID,
        }
    )
    assert text
    assert "20002" in text


def test_private_poke_without_sender_id_falls_back_to_user_id():
    """老载荷没有 sender_id 时按 user_id 判断，自己戳仍要丢弃。"""
    text = _render_poke(
        {
            "notice_type": "notify",
            "sub_type": "poke",
            "user_id": _SELF_ID,
            "target_id": "20002",
        }
    )
    assert text == ""


def test_group_poke_uses_sender_id_and_keeps_text():
    text = _render_poke(
        {
            "notice_type": "notify",
            "sub_type": "poke",
            "user_id": "20002",
            "sender_id": "20002",
            "target_id": _SELF_ID,
        },
        group_id="555",
    )
    assert "N20002" in text
    assert "戳了戳" in text
