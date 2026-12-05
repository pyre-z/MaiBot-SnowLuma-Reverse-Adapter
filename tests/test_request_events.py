"""``post_type=request`` 事件（好友申请 / 入群申请）的编解码与路由。"""

from types import SimpleNamespace

import pytest

from snowluma_reverse.config.sections import QQNoticeConfig
from snowluma_reverse.filters import QQNoticeFilter
from snowluma_reverse.protocol.request import QQRequestCodec
from snowluma_reverse.runtime.router import QQEventRouter


class Query:
    def __getattr__(self, name):
        async def query(*args, **kwargs):
            return None
        return query


@pytest.fixture
def request_codec(logger):
    return QQRequestCodec(logger, Query())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        # 好友申请：无 comment
        {"request_type": "friend", "user_id": "3853551884", "flag": "uid-abc", "comment": ""},
        # 好友申请：带验证消息
        {"request_type": "friend", "user_id": "2", "flag": "uid-def", "comment": "我是来自群聊的白子"},
        # 入群申请（有人申请加入本群）
        {"request_type": "group", "sub_type": "add", "group_id": "756889380", "user_id": "2", "flag": "slreq:1:2:756889380:2:0", "comment": "求进群"},
        # 入群邀请（本号被邀请）
        {"request_type": "group", "sub_type": "invite", "group_id": "756889380", "user_id": "3", "invited_id": "100", "flag": "slreq:1:3:756889380:1:0", "comment": ""},
        # 入群邀请（他人之间）
        {"request_type": "group", "sub_type": "invite", "group_id": "756889380", "user_id": "3", "invited_id": "9", "flag": "slreq:1:4:756889380:1:0"},
    ],
)
async def test_request_types_build_nonempty_host_message(request_codec, payload):
    payload.setdefault("self_id", "100")
    result = await request_codec.build_request_message_dict(payload)
    assert result is not None
    assert result["is_notify"] is True
    assert result["processed_plain_text"]
    assert result["message_id"].startswith("qq-request-")


@pytest.mark.asyncio
async def test_friend_request_keeps_flag_for_approval(request_codec):
    payload = {"request_type": "friend", "user_id": "2", "flag": "uid-abc", "comment": "hi", "self_id": "100"}
    result = await request_codec.build_request_message_dict(payload)
    config = result["message_info"]["additional_config"]
    # flag 必须原样出现在上下文里，插件审批只能靠它。
    assert config["napcat_request_flag"] == "uid-abc"
    assert config["napcat_request_type"] == "friend"
    assert config["napcat_request_payload"]["user_id"] == "2"
    assert "申请添加你为好友" in result["processed_plain_text"]


@pytest.mark.asyncio
async def test_group_request_targets_group_scope(request_codec):
    payload = {"request_type": "group", "sub_type": "add", "group_id": "756889380", "user_id": "2", "flag": "f", "self_id": "100"}
    result = await request_codec.build_request_message_dict(payload)
    config = result["message_info"]["additional_config"]
    assert config["platform_io_target_group_id"] == "756889380"
    assert "756889380" in result["processed_plain_text"]


@pytest.mark.asyncio
async def test_self_invite_uses_second_person(request_codec):
    payload = {
        "request_type": "group", "sub_type": "invite", "group_id": "756889380",
        "user_id": "3", "invited_id": "100", "flag": "f", "self_id": "100",
    }
    result = await request_codec.build_request_message_dict(payload)
    assert "邀请你加入" in result["processed_plain_text"]
    # 昵称查不到时退化成 QQ 号，不能渲染成「123（123）」
    assert "100（100）" not in result["processed_plain_text"]


@pytest.mark.asyncio
async def test_unknown_request_type_yields_none(request_codec):
    assert await request_codec.build_request_message_dict({"request_type": "future", "user_id": "2", "self_id": "100"}) is None
    assert await request_codec.build_request_message_dict({"post_type": "request", "self_id": "100"}) is None


def test_request_dedupe_key_prefers_flag(request_codec):
    payload = {"request_type": "friend", "user_id": "2", "flag": "uid-abc"}
    assert request_codec.build_request_dedupe_key(payload) == "request:friend:uid-abc"
    # flag 缺失时退回摘要，仍然稳定且可分。
    no_flag = {"request_type": "friend", "user_id": "2"}
    key = request_codec.build_request_dedupe_key(no_flag)
    assert key and key == request_codec.build_request_dedupe_key(no_flag)


def test_request_switches_default_on_and_can_be_disabled():
    filter_ = QQNoticeFilter(None)
    config = QQNoticeConfig()
    assert config.enable_friend_request is True
    assert config.enable_group_request is True
    assert filter_.is_request_event_allowed("friend", config)
    assert filter_.is_request_event_allowed("group", config)

    config.enable_friend_request = False
    assert not filter_.is_request_event_allowed("friend", config)
    assert filter_.is_request_event_allowed("group", config)


def test_request_respects_master_notice_switch():
    filter_ = QQNoticeFilter(None)
    config = QQNoticeConfig()
    config.enabled = False
    assert not filter_.is_request_event_allowed("friend", config)


def test_request_filter_rejects_blacklisted_applicant(logger):
    filter_ = QQNoticeFilter(logger)
    config = QQNoticeConfig()
    filters = SimpleNamespace(ban_user_id=["evil"], ban_qq_bot=False)
    assert not filter_.is_request_event_allowed(
        "friend", config, {"request_type": "friend", "user_id": "evil"}, filters
    )
    assert filter_.is_request_event_allowed(
        "friend", config, {"request_type": "friend", "user_id": "good"}, filters
    )


@pytest.mark.asyncio
async def test_router_dispatches_request_before_message_fallback(logger):
    """request 必须走独立分支，不能掉进「缺 post_type 时按 message 兜底」那段。"""
    calls = []

    class Router(QQEventRouter):
        async def handle_request_event(self, payload):
            calls.append("request")

        async def handle_inbound_message(self, payload):
            calls.append("message")

    settings = SimpleNamespace(server=SimpleNamespace(connection_id=""))
    router = Router(SimpleNamespace(), logger, "test", lambda: settings)
    router.bind_runtime(SimpleNamespace())
    await router.handle_transport_payload(
        {"post_type": "request", "request_type": "friend", "user_id": "2", "flag": "f", "self_id": "100"}
    )
    assert calls == ["request"]


@pytest.mark.asyncio
async def test_router_skips_unknown_request_type(logger):
    routed = []

    class Router(QQEventRouter):
        async def route_request_payload(self, payload, self_id, connection_id):
            routed.append(payload)

    runtime = SimpleNamespace()
    settings = SimpleNamespace(server=SimpleNamespace(connection_id=""))
    router = Router(SimpleNamespace(), logger, "test", lambda: settings)
    router.bind_runtime(runtime)
    await router.handle_request_event({"post_type": "request", "request_type": "future", "self_id": "100"})
    assert routed == []


@pytest.mark.asyncio
async def test_router_degrades_gracefully_when_host_rejects(logger):
    accepted = []

    class Router(QQEventRouter):
        async def route_request_payload(self, payload, self_id, connection_id):
            accepted.append("routed")

    runtime = SimpleNamespace()
    settings = SimpleNamespace(server=SimpleNamespace(connection_id=""))
    router = Router(SimpleNamespace(), logger, "test", lambda: settings)
    router.bind_runtime(runtime)
    await router.handle_request_event(
        {"post_type": "request", "request_type": "friend", "user_id": "2", "flag": "f", "self_id": "100"}
    )
    assert accepted == ["routed"]
