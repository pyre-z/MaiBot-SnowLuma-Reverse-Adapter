"""SnowLuma 消息网关组件。"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from maibot_sdk import MessageGateway

from .constants import SNOWLUMA_GATEWAY_NAME


# QQ 对非好友私聊的错误文案。出现它说明这条消息走错了通道（缺来源群），
# 重试不会变好，必须给出可执行的指引，否则模型会盲目重发好几次。
_TEMP_SESSION_ERROR_MARKERS = (
    "请先添加对方为好友",
    "result=16",
    "cannot send to user",
    "no such temp session",
)


def _is_temp_session_error(error_text: str) -> bool:
    """判断错误是否属于「临时会话通道缺失」。"""

    return any(marker in error_text for marker in _TEMP_SESSION_ERROR_MARKERS)


def _describe_send_failure(error_text: str, action_name: str, params: Mapping[str, Any]) -> str:
    """把对端错误翻译成模型能据以行动的话。

    Args:
        error_text: 对端返回的原始错误。
        action_name: 失败的 OneBot 动作名。
        params: 该动作的入参。

    Returns:
        str: 给模型看的失败说明。
    """

    if not _is_temp_session_error(error_text):
        return error_text

    is_private = action_name in {"send_private_msg", "send_msg"} and not params.get("group_id")
    if is_private:
        return (
            f"{error_text}｜原因：这是非好友私聊，QQ 只允许在群临时会话通道里回复，"
            "而这条消息缺少来源群号。不要重复发送同一条内容，也不要改写成别的说法重试；"
            "需要回复时请说明当前无法私聊送达。"
        )
    return f"{error_text}｜原因：该群临时会话已失效（对方未从群内发起或已超过 7 天窗口），重试无效。"


class QQMessageGatewayMixin:
    @MessageGateway(
        name=SNOWLUMA_GATEWAY_NAME,
        route_type="duplex",
        platform="qq",
        protocol="snowluma",
        description="SnowLuma / NapCat 反向 WebSocket 双工消息网关",
    )
    async def handle_snowluma_gateway(
        self,
        message: Dict[str, Any],
        route: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """处理 Host 出站消息并按画像发送到对端客户端。

        Args:
            message: Host 侧标准 ``MessageDict``。
            route: Platform IO 生成的路由信息。
            metadata: Platform IO 附带的投递元数据。
            **kwargs: 预留扩展参数。

        Returns:
            Dict[str, Any]: 标准化后的发送结果。
        """
        del metadata
        del kwargs

        runtime_bundle = self._require_runtime_bundle()
        debug_logger = self._debug_logger
        internal_message_id = str(message.get("message_id") or "").strip()

        try:
            actions = await runtime_bundle.outbound_codec.prepare_outbound_actions(message, route or {})
        except Exception as exc:
            return {"success": False, "error": str(exc)}

        responses: List[Mapping[str, Any]] = []
        for action_name, params in actions:
            if debug_logger is not None:
                debug_logger.log_raw_outbound(internal_message_id, action_name, params)
            try:
                response = await runtime_bundle.action_service.call_action(action_name, params)
            except Exception as exc:
                return {
                    "success": False,
                    "error": _describe_send_failure(str(exc), action_name, params),
                    "metadata": {"action": action_name, "retryable": _is_temp_session_error(str(exc))},
                }
            if not self._is_action_response_ok(response):
                raw_error = str(response.get("wording") or response.get("message") or "send failed")
                return {
                    "success": False,
                    "error": _describe_send_failure(raw_error, action_name, params),
                    "metadata": {
                        "action": action_name,
                        "retcode": response.get("retcode"),
                        "retryable": _is_temp_session_error(raw_error),
                    },
                }
            responses.append(response)

        external_message_id = ""
        for response in responses:
            response_data = response.get("data", {})
            if isinstance(response_data, Mapping):
                external_message_id = str(response_data.get("message_id") or "")
                if external_message_id:
                    break

        adapter_callbacks = []
        if internal_message_id and external_message_id and internal_message_id != external_message_id:
            adapter_callbacks.append(
                {
                    "name": "message_id_echo",
                    "payload": {
                        "content": {
                            "type": "echo",
                            "echo": internal_message_id,
                            "actual_id": external_message_id,
                        }
                    },
                }
            )

        return {
            "success": True,
            "external_message_id": external_message_id or None,
            "metadata": {
                "action": actions[0][0] if len(actions) == 1 else "multiple",
                "actions": [action_name for action_name, _ in actions],
                "adapter_callbacks": adapter_callbacks,
            },
        }

