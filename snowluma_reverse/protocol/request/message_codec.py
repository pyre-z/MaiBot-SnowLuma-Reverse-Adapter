"""申请事件编解码器（好友申请 / 入群申请）。"""

from __future__ import annotations

from typing import Any, Dict, Optional
from uuid import uuid4

import time

from ...services import QQQueryService
from ...types import QQPayload, QQPayloadDict
from ..notice.enricher import QQNoticeEntityResolver
from ..notice.helpers import build_payload_digest
from .renderer import QQRequestTextRenderer


class QQRequestCodec:
    """QQ ``post_type=request`` 事件编码器。

    输出结构与 :class:`QQNoticeCodec` 保持一致（``is_notify=True`` + ``processed_plain_text``），
    这样 Host 侧不需要为申请事件新增注入通道 —— 它和通知走同一条 ``route_message``。

    与通知的两点差异：

    1. 载荷里没有 ``notice_type``，只有 ``request_type``；``additional_config`` 用
       ``napcat_request_*`` 前缀，避免与通知键混用。
    2. 申请带 ``flag``，审批动作必须原样回传它。这里把 ``flag`` 一并写进
       ``additional_config``，插件据此审批，不必再去猜。
    """

    def __init__(self, logger: Any, query_service: QQQueryService) -> None:
        """初始化申请事件编码器。

        Args:
            logger: 插件日志对象。
            query_service: QQ 查询服务。
        """
        self._entity_resolver = QQNoticeEntityResolver(query_service)
        self._renderer = QQRequestTextRenderer()

    def clear_cache(self) -> None:
        """清空申请编解码层的短期缓存（断连时调用）。"""
        self._entity_resolver.clear_cache()

    async def build_request_message_dict(self, payload: QQPayload) -> Optional[QQPayloadDict]:
        """将 ``request`` 事件转换为 Host 可接受的消息字典。

        Args:
            payload: 对端推送的原始申请事件。

        Returns:
            Optional[QQPayloadDict]: 成功时返回标准 ``MessageDict``；无法识别时返回 ``None``。
        """
        request_type = str(payload.get("request_type") or "").strip()
        if not request_type:
            return None

        self_id = str(payload.get("self_id") or "").strip()
        # 入群申请带 group_id，好友申请只有 user_id。
        group_id = str(payload.get("group_id") or "").strip()
        user_id = str(payload.get("user_id") or "").strip()
        if not user_id:
            return None

        request_text = await self._renderer.build_request_text(
            payload,
            self._entity_resolver.resolve_display_name,
            self_id,
        )
        if not request_text:
            return None

        user_info = await self._entity_resolver.build_user_info(group_id=group_id, user_id=user_id)
        group_info = await self._entity_resolver.build_group_info(group_id) if group_id else None

        additional_config: Dict[str, Any] = {
            "napcat_request_type": request_type,
            "napcat_request_sub_type": str(payload.get("sub_type") or "").strip(),
            "napcat_request_flag": str(payload.get("flag") or "").strip(),
            "napcat_request_payload": dict(payload),
        }
        if group_id:
            additional_config["platform_io_target_group_id"] = group_id
        elif user_id:
            additional_config["platform_io_target_user_id"] = user_id

        message_info: Dict[str, Any] = {"user_info": user_info, "additional_config": additional_config}
        if group_info is not None:
            message_info["group_info"] = group_info

        timestamp_seconds = payload.get("time")
        if not isinstance(timestamp_seconds, (int, float)):
            timestamp_seconds = time.time()

        return {
            "account_id": self_id,
            "scope": None,
            "message_id": f"qq-request-{uuid4().hex}",
            "timestamp": str(float(timestamp_seconds)),
            "platform": "qq",
            "message_info": message_info,
            "raw_message": [{"type": "text", "data": request_text}],
            "is_mentioned": False,
            "is_at": False,
            "is_emoji": False,
            "is_picture": False,
            "is_command": False,
            "is_notify": True,
            "session_id": "",
            "processed_plain_text": request_text,
            "display_message": request_text,
        }

    def build_request_dedupe_key(self, payload: QQPayload) -> Optional[str]:
        """为 ``request`` 事件构造稳定的技术性去重键。

        同一份申请可能被对端重复推送（重连回灌、多消费者重复上报）。
        优先用 ``flag`` —— 它就是这份申请的服务端标识，天然稳定；
        缺失时退回载荷摘要。

        Args:
            payload: 对端推送的原始申请事件。

        Returns:
            Optional[str]: 若可以构造稳定去重键则返回该键，否则返回 ``None``。
        """
        request_type = str(payload.get("request_type") or "").strip()
        if not request_type:
            return None

        sub_type = str(payload.get("sub_type") or "").strip()
        suffix = f":{sub_type}" if sub_type else ""
        flag = str(payload.get("flag") or "").strip()
        if flag:
            return f"request:{request_type}{suffix}:{flag}"
        return f"request:{request_type}{suffix}:{build_payload_digest(payload)}"
