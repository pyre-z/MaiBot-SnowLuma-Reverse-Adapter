"""群临时会话（陌生人私聊）支持。

QQ 的群临时会话是一条受限通道：对方从群里点开私聊，不是好友也能发进来，但回复
必须带上来源群号（``send_private_msg(group_id=…)``），否则 QQ 按好友私聊处理并返回
``result=16 请先添加对方为好友``。

本模块只改适配器一侧，三件事：

1. **出站补来源群**：核心重建出站消息时只透传账号与作用域，来源群会丢。这里在
   ``send_service.after_build_message`` 补回去。
2. **提示词**：``maisaka.planner.before_request`` 注入一条系统说明，讲清来源群、
   说话人以及是否已是好友。
3. **聊天流命名**：``chat.receive.after_process`` 里改写入站消息的 ``user_cardname``，
   核心会用真实消息补齐聊天流身份，于是 WebUI 与会话记录都跟着变成
   ``[临时]昵称（来自群名）``。不直接写库，避免和核心的身份刷新互相覆盖。
"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional

from maibot_sdk import HookHandler
from maibot_sdk.types import ErrorPolicy, HookMode, HookOrder

TEMP_GROUP_KEY = "platform_io_temp_group_id"
TEMP_GROUP_NAME_KEY = "platform_io_temp_group_name"
TEMP_FLAG_KEY = "platform_io_temp_session"

# 好友列表缓存时长：避免每条消息都打一次 get_friend_list。
FRIEND_CACHE_TTL_SEC = 300.0
# 临时会话记录（按消息 ID / 用户）在内存里保留的时长，够覆盖 7 天回复窗口。
SESSION_RECORD_TTL_SEC = 7 * 24 * 3600.0

_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_MESSAGE_TAG = re.compile(r'<message\s+([^>]*)>')
_TAG_ATTR = re.compile(r'(\w+)="([^"]*)"')


class TempSessionMixin:
    """临时会话相关的 Hook 与辅助逻辑。"""

    def _init_temp_session_state(self) -> None:
        """初始化临时会话缓存。"""

        self._temp_records: Dict[str, Dict[str, Any]] = {}
        self._temp_friend_cache: Dict[str, Dict[str, Any]] = {}
        self._temp_group_name_cache: Dict[str, Dict[str, Any]] = {}

    # ---------- 配置 ----------

    def _temp_session_config(self) -> Any:
        """返回临时会话配置节；旧配置缺失时返回 ``None``。"""

        return getattr(self._load_settings(), "temp_session", None)

    def _temp_enabled(self) -> bool:
        """临时会话总开关。"""

        config = self._temp_session_config()
        return bool(config is not None and getattr(config, "enabled", True))

    # ---------- 出站：补来源群 ----------

    @HookHandler(
        "send_service.after_build_message",
        name="temp_session_route",
        description="临时会话出站时补回来源群号，否则 QQ 会按好友私聊拒收",
        mode=HookMode.BLOCKING,
        order=HookOrder.LATE,
        error_policy=ErrorPolicy.SKIP,
    )
    async def inject_temp_group_route(
        self, message: Any = None, stream_id: str = "", **kwargs: Any
    ) -> Dict[str, Any]:
        """把临时会话的来源群写回出站消息的 ``additional_config``。"""

        del kwargs
        if not self._temp_enabled() or not isinstance(message, dict):
            return {"action": "continue"}

        message_info = message.get("message_info")
        if not isinstance(message_info, dict):
            return {"action": "continue"}
        # 群聊出站天然带 group_info，不走临时会话通道。
        if message_info.get("group_info"):
            return {"action": "continue"}

        additional_config = message_info.get("additional_config")
        if not isinstance(additional_config, dict):
            additional_config = {}
            message_info["additional_config"] = additional_config

        target_user_id = str(additional_config.get("platform_io_target_user_id") or "").strip()
        temp_group_id = str(additional_config.get(TEMP_GROUP_KEY) or "").strip()

        if not temp_group_id:
            # 核心已透传时直接用；否则从入站记录里找，进程内存没有就回退查库。
            record = self._temp_record(stream_id) or self._temp_record(target_user_id)
            if not record:
                record = await self._temp_record_from_db(stream_id, target_user_id)
            if not record:
                return {"action": "continue"}
            temp_group_id = str(record.get("group_id") or "").strip()
            if not temp_group_id:
                return {"action": "continue"}
            additional_config[TEMP_GROUP_KEY] = temp_group_id
            group_name = str(record.get("group_name") or "").strip()
            if group_name:
                additional_config[TEMP_GROUP_NAME_KEY] = group_name

        additional_config[TEMP_FLAG_KEY] = True
        self.ctx.logger.debug(
            f"临时会话出站补来源群: user={target_user_id} group={temp_group_id} stream={stream_id[:8]}"
        )
        return {"action": "continue", "modified_kwargs": {"message": message}}

    # ---------- 入站：记录 + 改名 ----------

    @HookHandler(
        "chat.receive.after_process",
        name="temp_session_inbound",
        description="记录临时会话来源群，并把聊天流命名成 [临时]昵称（来自群名）",
        mode=HookMode.BLOCKING,
        order=HookOrder.LATE,
        error_policy=ErrorPolicy.SKIP,
    )
    async def remember_temp_session(self, message: Any = None, **kwargs: Any) -> Dict[str, Any]:
        """记住来源群；按配置改写消息身份，让核心把聊天流命名成临时会话样式。"""

        del kwargs
        if not self._temp_enabled() or not isinstance(message, dict):
            return {"action": "continue"}

        message_info = message.get("message_info")
        if not isinstance(message_info, dict) or message_info.get("group_info"):
            return {"action": "continue"}

        additional_config = message_info.get("additional_config")
        if not isinstance(additional_config, dict):
            return {"action": "continue"}

        group_id = str(additional_config.get(TEMP_GROUP_KEY) or "").strip()
        if not group_id:
            return {"action": "continue"}

        user_info = message_info.get("user_info")
        if not isinstance(user_info, dict):
            return {"action": "continue"}
        user_id = str(user_info.get("user_id") or "").strip()
        nickname = str(
            user_info.get("user_cardname") or user_info.get("user_nickname") or user_id
        ).strip()

        group_name = str(additional_config.get(TEMP_GROUP_NAME_KEY) or "").strip()
        if not group_name:
            group_name = await self._temp_resolve_group_name(group_id)
            if group_name:
                additional_config[TEMP_GROUP_NAME_KEY] = group_name

        message_id = str(message.get("message_id") or "").strip()
        record = {
            "group_id": group_id,
            "group_name": group_name,
            "user_id": user_id,
            "nickname": nickname,
            "at": time.time(),
        }
        self._temp_remember(f"msg:{message_id}", record)
        self._temp_remember(f"user:{user_id}", record)
        session_id = str(message.get("session_id") or "").strip()
        self._temp_remember(f"stream:{session_id}", record)

        config = self._temp_session_config()
        if config is None or not getattr(config, "rename_stream", True):
            return {"action": "continue"}

        display_name = _render(
            str(getattr(config, "stream_name_template", "") or ""),
            {
                "nickname": nickname,
                "user_id": user_id,
                "group_id": group_id,
                "group_name": group_name or group_id,
            },
        )
        if not display_name:
            return {"action": "continue"}

        # 只改展示用卡名，不动 user_id / 昵称原文：核心据此补齐聊天流身份，
        # WebUI 与 <message user="…"> 都会带上临时会话标记。
        user_info["user_cardname"] = display_name
        self.ctx.logger.debug(
            f"临时会话身份已标记: {display_name} (user={user_id} group={group_id})"
        )
        return {"action": "continue", "modified_kwargs": {"message": message}}

    # ---------- 提示词 ----------

    @HookHandler(
        "maisaka.planner.before_request",
        name="temp_session_prompt",
        description="临时会话时注入提示词，说明来源群与好友状态",
        mode=HookMode.BLOCKING,
        order=HookOrder.NORMAL,
        error_policy=ErrorPolicy.SKIP,
    )
    async def inject_temp_session_prompt(self, **kwargs: Any) -> Dict[str, Any]:
        """在 Planner 上下文里追加一条临时会话说明。"""

        base: Dict[str, Any] = {"action": "continue"}
        if not self._temp_enabled():
            return base
        config = self._temp_session_config()
        if config is None or not getattr(config, "inject_prompt", True):
            return base

        items = kwargs.get("items")
        if not isinstance(items, list) or not items:
            return base

        context = self._temp_context_from_items(items)
        if context is None:
            return base

        marker = f"temp_session:{context['message_id'] or context['group_id']}:{context['user_id']}"
        if _note_present(items, marker):
            return base

        is_friend = await self._temp_is_friend(context["user_id"])
        note = _render(
            str(getattr(config, "prompt_template", "") or ""),
            {
                "nickname": context["nickname"],
                "user_id": context["user_id"],
                "group_id": context["group_id"],
                "group_name": context["group_name"] or context["group_id"],
                "friend_state": str(
                    getattr(config, "friend_state_text_known", "")
                    if is_friend
                    else getattr(config, "friend_state_text", "")
                    or ""
                ),
            },
        )
        if not note:
            return base

        items.insert(0, _system_item(note, marker))
        kwargs["items"] = items
        self.ctx.logger.info(
            f"临时会话提示已注入: user={context['user_id']} "
            f"group={context['group_name'] or context['group_id']} 好友={is_friend}"
        )
        return {"action": "continue", "modified_kwargs": kwargs}

    # ---------- 辅助 ----------

    def _temp_remember(self, key: str, record: Mapping[str, Any]) -> None:
        """写入一条临时会话记录（带过期清理）。"""

        if not key or key.endswith(":"):
            return
        self._temp_records[key] = dict(record)
        if len(self._temp_records) > 512:
            now = time.time()
            stale = [
                item_key
                for item_key, item in self._temp_records.items()
                if now - float(item.get("at") or 0.0) > SESSION_RECORD_TTL_SEC
            ]
            for item_key in stale:
                self._temp_records.pop(item_key, None)

    async def _temp_record_from_db(self, stream_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        """插件重载后内存清空时，从历史消息里恢复来源群。

        临时会话的来源群只存在于入站消息的 ``additional_config`` 里，核心不会把它
        写进会话记录，所以这里直接读最近几条消息兜底。

        Args:
            stream_id: 聊天流 ID。
            user_id: 私聊目标 QQ 号。

        Returns:
            Optional[Dict[str, Any]]: 找到时返回 ``{group_id, group_name, ...}``。
        """

        if not stream_id:
            return None
        try:
            rows = await self.ctx.db.get(
                "Messages",
                filters={"session_id": stream_id},
                order_by="-timestamp",
                limit=10,
            )
        except Exception as exc:  # pragma: no cover - 查询失败按非临时会话处理
            self.ctx.logger.debug(f"临时会话来源群回查失败: {exc}")
            return None

        if not isinstance(rows, list):
            return None
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            extra = row.get("additional_config")
            if isinstance(extra, str):
                try:
                    extra = json.loads(extra)
                except Exception:
                    continue
            if not isinstance(extra, Mapping):
                continue
            group_id = str(extra.get(TEMP_GROUP_KEY) or "").strip()
            if not group_id:
                continue
            group_name = str(extra.get(TEMP_GROUP_NAME_KEY) or "").strip()
            record = {
                "group_id": group_id,
                "group_name": group_name,
                "user_id": user_id,
                "nickname": str(row.get("user_cardname") or row.get("user_nickname") or user_id),
                "at": time.time(),
            }
            if stream_id:
                self._temp_remember(f"stream:{stream_id}", record)
            if user_id:
                self._temp_remember(f"user:{user_id}", record)
            return record
        return None

    def _temp_record(self, key: str) -> Optional[Dict[str, Any]]:
        """按 key 取临时会话记录（兼容裸 user_id / stream_id）。"""
        if not key:
            return None
        for candidate in (key, f"stream:{key}", f"user:{key}"):
            record = self._temp_records.get(candidate)
            if not record:
                continue
            if time.time() - float(record.get("at") or 0.0) > SESSION_RECORD_TTL_SEC:
                self._temp_records.pop(candidate, None)
                continue
            return record
        return None

    async def _temp_resolve_group_name(self, group_id: str) -> str:
        """查群名，进程内缓存。"""

        if not group_id:
            return ""
        cached = self._temp_group_name_cache.get(group_id)
        if cached and time.time() - float(cached.get("at") or 0.0) < 3600.0:
            return str(cached.get("name") or "")

        name = ""
        query_service = getattr(self, "_query_service", None)
        if query_service is not None:
            try:
                info = await query_service.get_group_info(group_id, no_cache=False)
                if isinstance(info, Mapping):
                    name = str(info.get("group_name") or info.get("name") or "").strip()
            except Exception as exc:  # pragma: no cover - 查不到就退化成群号
                self.ctx.logger.debug(f"临时会话查群名失败: group={group_id} error={exc}")
        self._temp_group_name_cache[group_id] = {"name": name, "at": time.time()}
        return name

    async def _temp_is_friend(self, user_id: str) -> bool:
        """判断对方是否已是好友；查不到时按非好友处理（宁严勿宽）。"""

        if not user_id:
            return False
        cached = self._temp_friend_cache.get(user_id)
        if cached and time.time() - float(cached.get("at") or 0.0) < FRIEND_CACHE_TTL_SEC:
            return bool(cached.get("is_friend"))

        is_friend = False
        query_service = getattr(self, "_query_service", None)
        if query_service is not None:
            try:
                friends = await query_service.get_friend_list(no_cache=False) or []
                is_friend = any(
                    str((item or {}).get("user_id") or "") == user_id
                    for item in friends
                    if isinstance(item, Mapping)
                )
            except Exception as exc:  # pragma: no cover - 查询失败按非好友
                self.ctx.logger.debug(f"临时会话查好友失败: error={exc}")
        self._temp_friend_cache[user_id] = {"is_friend": is_friend, "at": time.time()}
        return is_friend

    def _temp_context_from_items(self, items: List[Any]) -> Optional[Dict[str, str]]:
        """从 Planner 上下文里定位当前这条临时会话。"""

        for item in reversed(items):
            if not isinstance(item, dict) or item.get("item_type") != "UserMessageItem":
                continue
            text = _item_text(item)
            if not text:
                continue
            attrs = _parse_message_tag(text)
            if not attrs:
                continue
            user_id = attrs.get("user") or ""
            message_id = attrs.get("msg_id") or ""
            record = self._temp_record(f"msg:{message_id}") or self._temp_record(f"user:{user_id}")
            if not record:
                continue
            # 同一用户可能先后从多个群发起临时会话，以消息 ID 命中优先。
            return {
                "message_id": message_id,
                "user_id": user_id or str(record.get("user_id") or ""),
                "nickname": str(record.get("nickname") or user_id),
                "group_id": str(record.get("group_id") or ""),
                "group_name": str(record.get("group_name") or ""),
            }
        return None


def _item_text(item: Mapping[str, Any]) -> str:
    """拼接一个 Context Item 的所有文本片段。"""

    parts = item.get("parts")
    if not isinstance(parts, list):
        return ""
    return "".join(
        str(part.get("text") or "")
        for part in parts
        if isinstance(part, Mapping) and part.get("type") == "text"
    )


def _parse_message_tag(text: str) -> Dict[str, str]:
    """解析 ``<message msg_id="…" time="…" user="…">`` 头部属性。"""

    match = _MESSAGE_TAG.search(text)
    if not match:
        return {}
    return {key: value for key, value in _TAG_ATTR.findall(match.group(1))}


def _render(template: str, values: Mapping[str, Any]) -> str:
    """按占位符渲染模板；未知占位符原样保留。"""

    if not template:
        return ""

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return str(values[key] or "") if key in values else match.group(0)

    return _PLACEHOLDER.sub(replace, template).strip()


def _note_present(items: List[Any], marker: str) -> bool:
    """判断本轮是否已经注入过同一条提示。"""

    for item in items:
        if isinstance(item, dict):
            text = _item_text(item)
            if text and marker in text:
                return True
    return False


def _system_item(note: str, marker: str) -> Dict[str, Any]:
    """构造可插入 Planner items 的 SystemMessageItem。"""

    return {
        "item_type": "SystemMessageItem",
        "meta": {
            "item_id": f"temp_session_{uuid.uuid4().hex}",
            "logical_turn_id": None,
            "timestamp": datetime.now().astimezone().isoformat(),
        },
        # 注释形式的去重标记不会额外占用模型注意力。
        "parts": [{"type": "text", "text": f"{note}\n<!-- {marker} -->"}],
    }


__all__ = ["TempSessionMixin", "TEMP_FLAG_KEY", "TEMP_GROUP_KEY", "TEMP_GROUP_NAME_KEY"]
