"""群临时会话链路回归测试。

覆盖三处曾经断掉的地方：
1. 入站从 ``sender.group_id`` 读来源群（OneBot v11 标准位置）。
2. 出站私聊带上来源群，走 ``send_private_msg(group_id=…)`` 临时会话通道。
3. 临时会话的提示词注入与聊天流命名。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from snowluma_reverse.profile import ProfileState, SNOWLUMA_PROFILE
from snowluma_reverse.protocol.inbound.envelope import QQInboundEnvelopeMixin
from snowluma_reverse.protocol.outbound.message_codec import QQOutboundCodec

TEMP_GROUP_ID = "756889380"
TEMP_GROUP_NAME = "DeepSeek大肥鱼养殖基地"
USER_ID = "3853551884"


class _StubEnvelope(QQInboundEnvelopeMixin):
    """只实现 build_message_dict 依赖的最小上下文。"""

    def __init__(self) -> None:
        self._profile_state = SimpleNamespace(profile=SimpleNamespace(client_type="snowluma"))
        self._group_name_cache: dict[str, str] = {}
        self._member_name_cache: dict = {}
        self._query_service = self
        self.member_card = ""
        self.member_query_count = 0
        self.member_lookup_fails = False

    async def get_group_info(self, group_id: str, no_cache: bool = False):
        return {"group_name": TEMP_GROUP_NAME}

    async def get_group_member_info(self, group_id: str, user_id: str, no_cache: bool = True):
        self.member_query_count += 1
        if self.member_lookup_fails:
            return None
        return {"user_id": user_id, "nickname": "白子云端数据库管理员", "card": self.member_card}

    async def convert_segments_with_metadata(self, payload, self_id):
        return ([{"type": "text", "data": {"text": "hi"}}], False, {})

    @staticmethod
    def build_plain_text(segments) -> str:
        return "hi"

    @staticmethod
    def _build_text_segment(text: str):
        return {"type": "text", "data": {"text": text}}


def _temp_payload() -> dict:
    """真实 SnowLuma 临时会话事件结构（来源群只在 sender.group_id）。"""

    return {
        "time": 1796352391,
        "self_id": 2187732207,
        "post_type": "message",
        "message_type": "private",
        "sub_type": "group",
        "message_id": 1981682228,
        "user_id": int(USER_ID),
        "sender": {
            "user_id": int(USER_ID),
            "nickname": "白子云端数据库管理员",
            "card": "",
            "group_id": int(TEMP_GROUP_ID),
        },
    }


@pytest.mark.asyncio
async def test_temp_session_reads_sender_group_id():
    """临时会话的来源群在 sender.group_id，必须能读出来。"""

    env = _StubEnvelope()
    payload = _temp_payload()
    built = await env.build_message_dict(payload, "2187732207", USER_ID, payload["sender"])
    config = built["message_info"]["additional_config"]

    assert config["platform_io_temp_group_id"] == TEMP_GROUP_ID
    assert config["platform_io_temp_group_name"] == TEMP_GROUP_NAME
    assert config["napcat_sub_type"] == "group"
    # 临时会话仍是私聊：不能出现 group_info。
    assert built["message_info"].get("group_info") is None


@pytest.mark.asyncio
async def test_friend_private_has_no_temp_group():
    """好友私聊不能带上来源群，否则会被误当临时会话。"""

    env = _StubEnvelope()
    payload = _temp_payload()
    payload["sub_type"] = "friend"
    payload["sender"].pop("group_id")
    built = await env.build_message_dict(payload, "2187732207", USER_ID, payload["sender"])
    config = built["message_info"]["additional_config"]

    assert "platform_io_temp_group_id" not in config
    assert config["napcat_sub_type"] == "friend"


@pytest.mark.asyncio
async def test_temp_session_resolves_nickname_from_group_member():
    """推送没带昵称时，要从来源群补查，而不是退化成 QQ 号。"""

    env = _StubEnvelope()
    payload = _temp_payload()
    payload["sender"]["nickname"] = ""  # 实测：临时会话推送里就是空串
    built = await env.build_message_dict(payload, "2187732207", USER_ID, payload["sender"])
    info = built["message_info"]["user_info"]

    assert info["user_nickname"] == "白子云端数据库管理员"
    assert info["user_nickname"] != USER_ID


@pytest.mark.asyncio
async def test_temp_session_prefers_group_card_over_nickname():
    """群名片优先：群里怎么叫他，就怎么记。"""

    env = _StubEnvelope()
    env.member_card = "白子"
    payload = _temp_payload()
    payload["sender"]["nickname"] = ""
    built = await env.build_message_dict(payload, "2187732207", USER_ID, payload["sender"])
    info = built["message_info"]["user_info"]

    assert info["user_nickname"] == "白子云端数据库管理员"
    assert info["user_cardname"] == "白子"


@pytest.mark.asyncio
async def test_temp_session_nickname_lookup_is_cached():
    """补查要缓存，别每条消息都打一次对端。"""

    env = _StubEnvelope()
    payload = _temp_payload()
    payload["sender"]["nickname"] = ""

    await env.build_message_dict(payload, "2187732207", USER_ID, payload["sender"])
    await env.build_message_dict(payload, "2187732207", USER_ID, payload["sender"])

    assert env.member_query_count == 1


@pytest.mark.asyncio
async def test_temp_session_survives_member_lookup_failure():
    """查不到群成员信息时，退回 QQ 号，不能抛异常。"""

    env = _StubEnvelope()
    env.member_lookup_fails = True
    payload = _temp_payload()
    payload["sender"]["nickname"] = ""
    built = await env.build_message_dict(payload, "2187732207", USER_ID, payload["sender"])

    assert built["message_info"]["user_info"]["user_nickname"] == USER_ID


@pytest.mark.asyncio
async def test_group_message_keeps_target_group():
    """群聊仍按群消息发送，group_id 取自顶层。"""

    env = _StubEnvelope()
    payload = {
        "time": 1,
        "self_id": 2187732207,
        "message_type": "group",
        "message_id": 99,
        "group_id": int(TEMP_GROUP_ID),
        "user_id": int(USER_ID),
        "sender": {"user_id": int(USER_ID), "nickname": "x"},
    }
    built = await env.build_message_dict(payload, "2187732207", USER_ID, payload["sender"])
    config = built["message_info"]["additional_config"]

    assert config["platform_io_target_group_id"] == TEMP_GROUP_ID
    assert "platform_io_temp_group_id" not in config


def _codec() -> QQOutboundCodec:
    return QQOutboundCodec(ProfileState(SNOWLUMA_PROFILE))


def _outbound_message(additional: dict) -> dict:
    return {
        "message_id": "m1",
        "account_id": "2187732207",
        "message_info": {
            "user_info": {"user_id": "2187732207", "user_nickname": "bot", "user_cardname": None},
            "group_info": None,
            "additional_config": additional,
        },
        "raw_message": [{"type": "text", "data": {"text": "hi"}}],
    }


def test_private_send_without_temp_group():
    """普通私聊不带 group_id。"""

    actions = _codec().build_outbound_actions(
        _outbound_message({"platform_io_target_user_id": USER_ID}), {}
    )
    action, params = actions[0]

    assert action in {"send_msg", "send_private_msg"}
    assert params.get("user_id") == USER_ID
    assert "group_id" not in params


def test_private_send_carries_temp_group():
    """临时会话必须带上来源群，否则 QQ 按好友私聊拒收。"""

    actions = _codec().build_outbound_actions(
        _outbound_message(
            {
                "platform_io_target_user_id": USER_ID,
                "platform_io_temp_group_id": TEMP_GROUP_ID,
            }
        ),
        {},
    )
    action, params = actions[0]

    assert params.get("group_id") == TEMP_GROUP_ID
    assert params.get("user_id") == USER_ID
    assert params.get("message_type") == "private"


def test_group_send_ignores_temp_group():
    """群聊出站不会被残留的临时群号影响。"""

    message = _outbound_message(
        {"platform_io_target_user_id": USER_ID, "platform_io_temp_group_id": TEMP_GROUP_ID}
    )
    message["message_info"]["group_info"] = {"group_id": TEMP_GROUP_ID, "group_name": "G"}
    action, params = _codec().build_outbound_actions(message, {})[0]

    assert params.get("message_type") == "group" or action == "send_group_msg"
    assert params.get("group_id") == TEMP_GROUP_ID


# ---------- 插件 Hook 行为 ----------


class _Logger:
    def debug(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass


class _Ctx:
    """最小 PluginContext：只提供 logger 与 db。"""

    logger = _Logger()

    def __init__(self, rows=None) -> None:
        self.rows = rows or []

    class _Db:
        def __init__(self, rows) -> None:
            self.rows = rows

        async def save(self, *args, **kwargs):
            return None

        async def get(self, *args, **kwargs):
            return self.rows

    @property
    def db(self):
        return _Ctx._Db(self.rows)


class _Query:
    def __init__(self, friends=(), group_name=TEMP_GROUP_NAME) -> None:
        self._friends = list(friends)
        self._group_name = group_name

    async def get_friend_list(self, no_cache: bool = False):
        return self._friends

    async def get_group_info(self, group_id: str, no_cache: bool = False):
        return {"group_name": self._group_name}


def _plugin(rows=None, friends=()):
    from snowluma_reverse.config import QQPluginSettings
    from snowluma_reverse.plugin import SnowLumaAdapterPlugin

    plugin = SnowLumaAdapterPlugin()
    plugin._set_context(_Ctx(rows))
    plugin._query_service = _Query(friends)
    plugin.set_plugin_config(QQPluginSettings().model_dump())
    return plugin


def _inbound_temp_message() -> dict:
    return {
        "message_id": "1981682228",
        "session_id": "sess-temp",
        "message_info": {
            "user_info": {"user_id": USER_ID, "user_nickname": "白子", "user_cardname": None},
            "group_info": None,
            "additional_config": {
                "platform_io_target_user_id": USER_ID,
                "platform_io_temp_group_id": TEMP_GROUP_ID,
                "platform_io_temp_group_name": TEMP_GROUP_NAME,
            },
        },
    }


@pytest.mark.asyncio
async def test_inbound_hook_marks_stream_name():
    """聊天流名要变成 [临时]昵称（来自群名）。"""

    plugin = _plugin()
    message = _inbound_temp_message()
    await plugin.remember_temp_session(message=message)

    card = message["message_info"]["user_info"]["user_cardname"]
    assert card == f"[临时]白子（来自{TEMP_GROUP_NAME}）"
    assert plugin._temp_record(f"user:{USER_ID}")["group_id"] == TEMP_GROUP_ID


@pytest.mark.asyncio
async def test_prompt_injected_once_with_group_and_friend_state():
    """提示词要带来源群与好友状态，且同一轮不重复注入。"""

    plugin = _plugin()
    await plugin.remember_temp_session(message=_inbound_temp_message())

    items = [
        {
            "item_type": "UserMessageItem",
            "meta": {},
            "parts": [
                {"type": "text", "text": f'<message msg_id="1981682228" time="10:46:31" user="{USER_ID}">\nhi'}
            ],
        }
    ]
    await plugin.inject_temp_session_prompt(items=items, session_id="sess-temp")

    assert len(items) == 2
    note = items[0]["parts"][0]["text"]
    assert TEMP_GROUP_NAME in note
    assert USER_ID in note
    assert "不是好友" in note or "还不是好友" in note

    # 第二轮同一消息不应再插入。
    await plugin.inject_temp_session_prompt(items=items, session_id="sess-temp")
    assert len(items) == 2


@pytest.mark.asyncio
async def test_prompt_says_friend_when_listed():
    """已在好友列表时，提示词应改口。"""

    plugin = _plugin(friends=[{"user_id": USER_ID}])
    await plugin.remember_temp_session(message=_inbound_temp_message())
    items = [
        {
            "item_type": "UserMessageItem",
            "meta": {},
            "parts": [
                {"type": "text", "text": f'<message msg_id="1981682228" time="10:46:31" user="{USER_ID}">\nhi'}
            ],
        }
    ]
    await plugin.inject_temp_session_prompt(items=items, session_id="sess-temp")

    note = items[0]["parts"][0]["text"]
    assert "已经是好友" in note


@pytest.mark.asyncio
async def test_outbound_hook_recovers_group_from_db():
    """插件重载、内存为空时，要从消息库恢复来源群。"""

    row = {
        "session_id": "sess-temp",
        "user_cardname": None,
        "user_nickname": "白子",
        "additional_config": json.dumps(
            {
                "platform_io_temp_group_id": TEMP_GROUP_ID,
                "platform_io_temp_group_name": TEMP_GROUP_NAME,
            }
        ),
    }
    plugin = _plugin(rows=[row])
    message = _outbound_message({"platform_io_target_user_id": USER_ID})

    await plugin.inject_temp_group_route(message=message, stream_id="sess-temp")

    config = message["message_info"]["additional_config"]
    assert config["platform_io_temp_group_id"] == TEMP_GROUP_ID
    assert config["platform_io_temp_session"] is True


@pytest.mark.asyncio
async def test_outbound_hook_leaves_friend_chat_untouched():
    """查不到来源群时不能瞎加 group_id。"""

    plugin = _plugin(rows=[])
    message = _outbound_message({"platform_io_target_user_id": USER_ID})

    await plugin.inject_temp_group_route(message=message, stream_id="sess-friend")

    assert "platform_io_temp_group_id" not in message["message_info"]["additional_config"]


# ---------- 群消息确认不能把临时会话误判成群聊 ----------


def _action_service():
    from snowluma_reverse.profile import ProfileState, SNOWLUMA_PROFILE
    from snowluma_reverse.services.action_service import QQActionService

    return QQActionService(
        transport=SimpleNamespace(call_action=None),
        profile_state=ProfileState(SNOWLUMA_PROFILE),
        logger=_Logger(),
    )


@pytest.mark.asyncio
async def test_temp_private_send_skips_group_confirmation():
    """临时会话是私聊：带 group_id 也不该去查群序号（否则假失败并触发重发）。"""

    service = _action_service()

    async def explode(*args, **kwargs):
        raise AssertionError("临时会话不应调用 get_msg 校验群序号")

    service._transport.call_action = explode

    await service._confirm_group_delivery(
        "send_msg",
        {"message_type": "private", "user_id": USER_ID, "group_id": TEMP_GROUP_ID},
        {"status": "ok", "retcode": 0, "data": {"message_id": 123}},
    )


@pytest.mark.asyncio
async def test_group_send_still_confirms():
    """真群消息仍然要校验群序号，这条保护不能被顺手删掉。"""

    service = _action_service()

    async def fake_call(action, params):
        return {
            "status": "ok",
            "retcode": 0,
            "data": {
                "message_type": "group",
                "group_id": int(TEMP_GROUP_ID),
                "message_id": params["message_id"],
                "message_seq": 42,
            },
        }

    service._transport.call_action = fake_call

    await service._confirm_group_delivery(
        "send_msg",
        {"message_type": "group", "group_id": TEMP_GROUP_ID},
        {"status": "ok", "retcode": 0, "data": {"message_id": 123}},
    )


@pytest.mark.asyncio
async def test_group_send_without_seq_still_fails():
    """群消息拿不到真实序号时仍算失败，避免把假成功写进库。"""

    service = _action_service()

    async def fake_call(action, params):
        return {"status": "ok", "retcode": 0, "data": {"message_type": "group", "message_id": 123}}

    service._transport.call_action = fake_call

    with pytest.raises(RuntimeError, match="群消息投递未确认"):
        await service._confirm_group_delivery(
            "send_msg",
            {"message_type": "group", "group_id": TEMP_GROUP_ID},
            {"status": "ok", "retcode": 0, "data": {"message_id": 123}},
        )
