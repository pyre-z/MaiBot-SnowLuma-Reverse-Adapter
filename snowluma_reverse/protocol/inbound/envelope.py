"""Inbound event/message envelope normalization."""

from __future__ import annotations

import time
from typing import Any, Dict, Mapping, Tuple

from ...types import QQPayload

# 临时会话成员昵称缓存时长（秒）。对方改昵称/改群名片不会很频繁，
# 5 分钟内复用可以避免每条消息都多打一次对端查询。
_MEMBER_NAME_TTL = 300.0


class QQInboundEnvelopeMixin:
    async def build_message_dict(
        self,
        payload: QQPayload,
        self_id: str,
        sender_user_id: str,
        sender: Mapping[str, Any],
    ) -> Dict[str, Any]:
        """构造 Host 侧可接受的 ``MessageDict``。

        Args:
            payload: 原始消息事件。
            self_id: 当前机器人账号 ID。
            sender_user_id: 发送者用户 ID。
            sender: 发送者信息字典。

        Returns:
            Dict[str, Any]: 规范化后的 ``MessageDict``。
        """
        message_type = str(payload.get("message_type") or "").strip() or "private"
        # 群临时会话：OneBot v11 把来源群放在 sender.group_id（顶层没有 group_id），
        # 而群聊消息的来源群在顶层 group_id。两者都要读，否则临时会话的来源群会丢。
        raw_group_id = str(payload.get("group_id") or "").strip()
        sender_group_id = str(sender.get("group_id") or "").strip()
        sub_type = str(payload.get("sub_type") or "").strip()
        # 会话类型必须以 message_type 为准：临时会话带有 group_id 但仍是私聊。
        is_group_chat = message_type == "group"
        is_temp_session = (not is_group_chat) and bool(sender_group_id or raw_group_id)
        if is_group_chat:
            group_id = raw_group_id
        elif is_temp_session:
            # 优先用 sender.group_id（OneBot v11 标准位置），兼容部分实现对顶层的填充。
            group_id = sender_group_id or raw_group_id
        else:
            group_id = ""
        # SnowLuma 的推送不带 group_name，需要查询对端补全（移植自 SnowLuma 适配器）；
        # NapCat 推送自带该字段，查询不会触发。临时会话也用同一来源群查名字，供
        # 提示词与聊天流命名使用。
        group_name = await self._resolve_group_name(payload, group_id) if group_id else ""
        # 临时会话的推送可能不带昵称（QQ 没下发 memberName，对方也不是好友，
        # SnowLuma 查好友表也补不上）→ nickname 会退化成 QQ 号。这里向来源群补查。
        sender_nickname = str(sender.get("nickname") or "").strip()
        sender_card = str(sender.get("card") or "").strip()
        if is_temp_session and group_id and not (sender_nickname or sender_card):
            member_nick, member_card = await self._resolve_temp_member_name(group_id, sender_user_id)
            sender_nickname = member_nick
            sender_card = sender_card or member_card
        user_nickname = sender_nickname or sender_card or sender_user_id
        user_cardname = sender_card or None

        raw_message, is_at, platform_card_payloads = await self.convert_segments_with_metadata(payload, self_id)
        if not raw_message:
            raw_message = [self._build_text_segment("[unsupported]")]

        plain_text = self.build_plain_text(raw_message)
        timestamp_seconds = payload.get("time")
        if not isinstance(timestamp_seconds, (int, float)):
            timestamp_seconds = time.time()

        additional_config: Dict[str, Any] = {
            "napcat_message_type": message_type,
            "client_type": self._profile_state.profile.client_type,
        }
        if sub_type:
            additional_config["napcat_sub_type"] = sub_type
        if is_group_chat and group_id:
            additional_config["platform_io_target_group_id"] = group_id
        else:
            additional_config["platform_io_target_user_id"] = sender_user_id
            if is_temp_session and group_id:
                # 临时会话来源群：出站链路必须带回去，SnowLuma 才能发进这条临时会话。
                additional_config["platform_io_temp_group_id"] = group_id
                additional_config["platform_io_temp_group_name"] = group_name
        if platform_card_payloads:
            additional_config["platform_card_payloads"] = platform_card_payloads

        message_info: Dict[str, Any] = {
            "user_info": {
                "user_id": sender_user_id,
                "user_nickname": user_nickname,
                "user_cardname": user_cardname,
            },
            "additional_config": additional_config,
        }
        if is_group_chat and group_id:
            message_info["group_info"] = {"group_id": group_id, "group_name": group_name}

        # message_id 是平台侧消息的主键，缺失时无法引用/去重/撤回；
        # 明确报错丢弃该消息，不合成内部 ID 掩盖对端数据问题。
        message_id = str(payload.get("message_id") or "").strip()
        if not message_id:
            raise ValueError("入站消息缺少 message_id")
        has_picture = any(
            isinstance(segment, Mapping) and str(segment.get("type") or "") in {"image", "picture"}
            for segment in raw_message
        )
        return {
            "message_id": message_id,
            "timestamp": str(float(timestamp_seconds)),
            "platform": "qq",
            "account_id": self_id,
            "scope": None,
            "message_info": message_info,
            "raw_message": raw_message,
            "is_mentioned": is_at,
            "is_at": is_at,
            "is_emoji": False,
            "is_picture": has_picture,
            "is_command": plain_text.startswith("/"),
            "is_notify": False,
            "session_id": "",
            "processed_plain_text": plain_text,
            "display_message": plain_text,
        }

    async def _resolve_group_name(self, payload: Mapping[str, Any], group_id: str) -> str:
        """解析群名称：优先推送字段，缺失时查询对端 ``get_group_info`` 并缓存。

        移植自 SnowLuma 适配器：SnowLuma 的推送不带 ``group_name``，
        仅靠 payload 会全部退化成 ``group_<id>``。

        Args:
            payload: 原始消息事件。
            group_id: 当前消息所在群号；私聊消息为空字符串。

        Returns:
            str: 解析出的群名称；私聊或查询失败时返回空串或 ``group_<id>`` 占位。
        """
        if not group_id:
            return ""

        raw_group_name = str(payload.get("group_name") or "").strip()
        if raw_group_name:
            self._group_name_cache[group_id] = raw_group_name
            return raw_group_name

        cached_group_name = self._group_name_cache.get(group_id, "")
        if cached_group_name:
            return cached_group_name

        try:
            group_info = await self._query_service.get_group_info(group_id)
        except Exception as exc:
            self._logger.debug(f"查询群名称失败: group_id={group_id} error={exc}")
            return f"group_{group_id}"

        if group_info is not None:
            resolved_group_name = str(group_info.get("group_name") or "").strip()
            if resolved_group_name:
                self._group_name_cache[group_id] = resolved_group_name
                return resolved_group_name

        return f"group_{group_id}"

    async def _resolve_temp_member_name(self, group_id: str, user_id: str) -> Tuple[str, str]:
        """补查临时会话发起人在来源群的昵称与群名片。

        SnowLuma 的临时会话推送里 ``sender.nickname`` 常常是空串：QQ 没在
        ``responseHead.grp`` 下发 ``memberName``，而对方又不是好友，
        SnowLuma 回退查好友表也拿不到，于是昵称退化成 QQ 号。
        但对方必然在那个群里，所以用 ``get_group_member_info`` 一定能问到。

        Args:
            group_id: 临时会话的来源群号。
            user_id: 对方 QQ 号。

        Returns:
            Tuple[str, str]: ``(昵称, 群名片)``；查询失败返回 ``("", "")``。
        """

        cache_key = f"{group_id}:{user_id}"
        cached = self._member_name_cache.get(cache_key)
        if cached and time.time() - cached[2] < _MEMBER_NAME_TTL:
            return cached[0], cached[1]

        try:
            member_info = await self._query_service.get_group_member_info(group_id, user_id)
        except Exception as exc:
            self._logger.debug(
                f"查询临时会话成员信息失败: group_id={group_id} user_id={user_id} error={exc}"
            )
            return "", ""

        if not isinstance(member_info, Mapping):
            return "", ""

        nickname = str(member_info.get("nickname") or "").strip()
        card = str(member_info.get("card") or "").strip()
        if not (nickname or card):
            return "", ""

        self._member_name_cache[cache_key] = (nickname, card, time.time())
        return nickname, card
