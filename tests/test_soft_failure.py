"""QZone 只读接口的「软失败」契约。

对方空间保密时 QQ 返回 ``-10031``：这是正常业务结果，不能让适配器抛异常
（宿主会为每次隐私拦截打一条 ERRO + traceback），而应把失败响应交给调用方
判定。写接口与传输层故障仍然抛异常。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, cast

import pytest

from snowluma_reverse.profile import NAPCAT_PROFILE, ProfileState, SNOWLUMA_PROFILE
from snowluma_reverse.services.action_service import QQActionService

QZONE_PRIVATE = {
    "status": "failed",
    "retcode": -10031,
    "message": "qzone msglist failed: code=-10031 对不起,主人设置了保密,您没有权限查看",
    "data": None,
}


class StubTransport:
    def __init__(self, response: Dict[str, Any]):
        self.response = response
        self.calls: List[tuple[str, Dict[str, Any]]] = []

    async def call_action(self, action_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        self.calls.append((action_name, params))
        return self.response


class ExplodingTransport:
    async def call_action(self, action_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        raise ConnectionError("socket closed")


def test_business_failure_is_returned_when_raise_on_failure_is_false(logger):
    transport = StubTransport(QZONE_PRIVATE)
    service = QQActionService(logger, cast(Any, transport), ProfileState(SNOWLUMA_PROFILE))
    response = asyncio.run(service.call_action("get_qzone_msg_list", {"num": 10}, raise_on_failure=False))
    assert response == QZONE_PRIVATE
    assert transport.calls == [("get_qzone_msg_list", {"num": 10})]


def test_business_failure_still_raises_by_default(logger):
    service = QQActionService(logger, cast(Any, StubTransport(QZONE_PRIVATE)), ProfileState(SNOWLUMA_PROFILE))
    with pytest.raises(RuntimeError, match="-10031"):
        asyncio.run(service.call_action("get_qzone_msg_list", {"num": 10}))


def test_transport_error_raises_even_in_soft_mode(logger):
    service = QQActionService(logger, cast(Any, ExplodingTransport()), ProfileState(SNOWLUMA_PROFILE))
    with pytest.raises(RuntimeError, match="对端动作执行失败"):
        asyncio.run(service.call_action("get_qzone_msg_list", {}, raise_on_failure=False))


def test_napcat_profile_keeps_soft_mode(logger):
    """软失败与画像无关：NapCat 画像下同样把失败响应交回调用方。"""
    service = QQActionService(logger, cast(Any, StubTransport(QZONE_PRIVATE)), ProfileState(NAPCAT_PROFILE))
    response = asyncio.run(service.call_action("get_qzone_msg_list", {}, raise_on_failure=False))
    assert response["retcode"] == -10031
