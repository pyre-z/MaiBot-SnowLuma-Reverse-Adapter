"""入站消息过滤。"""

from __future__ import annotations

import re
from typing import Any, List, Mapping, Pattern

from .config import QQFilterConfig, QQNoticeConfig


class QQRegexFilter:
    """正则表达式消息内容过滤器。

    通过配置的正则表达式列表对消息纯文本进行匹配，
    支持黑名单（匹配则丢弃）和白名单（仅放行匹配）两种模式。
    """

    def __init__(self, logger: Any) -> None:
        """初始化正则表达式过滤器。

        Args:
            logger: 插件日志对象。
        """
        self._logger = logger
        self._compiled_patterns: List[Pattern[str]] = []
        self._source_patterns: List[str] = []

    def reload_patterns(self, patterns: List[str]) -> None:
        """根据正则表达式列表重新编译。

        无效的正则表达式会被记录警告并跳过。

        Args:
            patterns: 正则表达式字符串列表。
        """
        compiled: List[Pattern[str]] = []
        source: List[str] = []
        for pattern_text in patterns:
            try:
                compiled.append(re.compile(pattern_text))
                source.append(pattern_text)
            except re.error as exc:
                self._logger.warning(f"正则过滤器忽略无效正则表达式 '{pattern_text}': {exc}")
        self._compiled_patterns = compiled
        self._source_patterns = source
        self._logger.debug(
            f"正则过滤器已加载 {len(compiled)} 条规则: {source}"
        )

    def is_message_allowed(self, plain_text: str, filter_config: QQFilterConfig) -> bool:
        """检查消息文本是否通过正则表达式过滤。

        Args:
            plain_text: 消息纯文本内容。
            filter_config: 当前生效的消息过滤配置。

        Returns:
            bool: 若消息允许继续进入 Host，则返回 ``True``。
        """
        if not filter_config.regex_filter_enabled:
            return True

        if not self._compiled_patterns:
            if filter_config.regex_filter_mode == "whitelist":
                self._log_regex_rejection(
                    filter_config.regex_filter_show_dropped,
                    "消息未匹配白名单正则过滤器（无有效规则），消息被丢弃",
                )
                return False
            return True

        matched = self._matches_any_pattern(plain_text)

        if filter_config.regex_filter_mode == "blacklist":
            # 黑名单模式：匹配则丢弃
            if matched:
                self._log_regex_rejection(
                    filter_config.regex_filter_show_dropped,
                    f"消息匹配黑名单正则，消息被丢弃: {plain_text!r}",
                )
                return False
            return True

        # 白名单模式：不匹配则丢弃
        if not matched:
            self._log_regex_rejection(
                filter_config.regex_filter_show_dropped,
                f"消息未匹配白名单正则，消息被丢弃: {plain_text!r}",
            )
            return False
        return True

    def _matches_any_pattern(self, text: str) -> bool:
        """判断文本是否匹配任意一条已编译的正则表达式。

        Args:
            text: 待匹配的文本。

        Returns:
            bool: 若匹配到任意一条正则，则返回 ``True``。
        """
        for pattern in self._compiled_patterns:
            if pattern.search(text):
                return True
        return False

    def _log_regex_rejection(self, enabled: bool, message: str) -> None:
        """按配置决定是否记录正则过滤丢弃日志。"""
        if enabled:
            self._logger.warning(message)


class QQNoticeFilter:
    """通知事件类型过滤器。

    依据通知事件配置，按白名单方式决定某类通知是否允许注入 Host：
    仅明确启用的类型放行，未列出的类型（如输入状态 ``notify.input_status``）默认丢弃。
    """

    _NOTICE_TYPE_FIELDS = {
        "friend_recall": "enable_friend_recall",
        "group_recall": "enable_group_recall",
        "group_ban": "enable_group_ban",
        "group_msg_emoji_like": "enable_group_msg_emoji_like",
        "group_upload": "enable_group_upload",
        "group_increase": "enable_group_increase",
        "group_decrease": "enable_group_decrease",
        "group_admin": "enable_group_admin",
        "essence": "enable_essence",
        "friend_add": "enable_friend_add",
        "group_card": "enable_group_card",
        "bot_offline": "enabled",
    }

    # request 类事件按 request_type 分流，与 notice 的开关分开维护。
    _REQUEST_TYPE_FIELDS = {
        "friend": "enable_friend_request",
        "group": "enable_group_request",
    }

    def __init__(self, logger: Any) -> None:
        """初始化通知事件过滤器。

        Args:
            logger: 插件日志对象。
        """
        self._logger = logger

    def is_notice_event_allowed(
        self,
        notice_type: str,
        sub_type: str,
        notice_config: QQNoticeConfig,
        payload: Any = None,
        filter_config: Any = None,
    ) -> bool:
        """判断指定通知事件是否允许注入 Host。

        先按事件类型白名单判断开关，再检查事件涉及的每个用户是否在消息过滤
        黑名单里 —— 通知可能同时涉及发起者、操作者和目标，任一命中都丢弃，
        否则拉黑的人点个戳或撤回一条消息仍会进入上下文。

        Args:
            notice_type: 通知事件主类型。
            sub_type: 通知事件子类型；无子类型时为空字符串。
            notice_config: 当前生效的通知事件配置。
            payload: 原始通知载荷；为 ``None`` 时跳过黑名单检查（兼容旧调用）。
            filter_config: 当前生效的消息过滤配置；含 ``ban_user_id`` 黑名单。

        Returns:
            bool: 若该通知允许继续进入 Host，则返回 ``True``。
        """
        if not self._is_notice_type_enabled(notice_type, sub_type, notice_config):
            return False
        if payload is not None and filter_config is not None:
            if self._notice_hits_blacklist(payload, filter_config):
                return False
        return True

    def is_request_event_allowed(
        self,
        request_type: str,
        notice_config: QQNoticeConfig,
        payload: Any = None,
        filter_config: Any = None,
    ) -> bool:
        """判断指定 request 类事件（好友申请 / 入群申请）是否允许注入 Host。

        request 与 notice 是两条不同的 OneBot 事件通道，开关也分开维护：
        notice 走 ``enable_*`` 的 notice 字段，request 只看 ``request_type``。

        Args:
            request_type: ``friend`` 或 ``group``。
            notice_config: 当前生效的通知事件配置。
            payload: 原始 request 载荷；为 ``None`` 时跳过黑名单检查。
            filter_config: 当前生效的消息过滤配置；含 ``ban_user_id`` 黑名单。

        Returns:
            bool: 若该申请允许继续进入 Host，则返回 ``True``。
        """
        if not notice_config.enabled:
            return False

        field_name = self._REQUEST_TYPE_FIELDS.get(request_type)
        if field_name is None:
            # 未识别的 request_type（未来新增类型）默认不传递
            return False
        if not bool(getattr(notice_config, field_name)):
            return False

        if payload is not None and filter_config is not None:
            if self._notice_hits_blacklist(payload, filter_config):
                return False
        return True

    def _notice_hits_blacklist(self, payload: Any, filter_config: Any) -> bool:
        """检查通知载荷里涉及的任一用户是否被拉黑。

        Args:
            payload: 原始 OneBot 通知载荷。
            filter_config: 消息过滤配置。

        Returns:
            bool: 命中黑名单返回 ``True``。
        """
        blacklist = {
            str(item).strip()
            for item in (getattr(filter_config, "ban_user_id", None) or [])
            if str(item).strip()
        }
        if not blacklist:
            return False

        payload_mapping: Mapping[str, Any] = payload if isinstance(payload, Mapping) else {}
        # 通知的参与者分散在不同字段：戳一戳是 user_id/target_id，
        # 撤回是 user_id/operator_id，群管理是 user_id/operator_id。
        for field_name in (
            "user_id",
            "operator_id",
            "target_id",
            "sender_id",
            "sub_id",
        ):
            candidate = str(payload_mapping.get(field_name) or "").strip()
            if candidate and candidate in blacklist:
                self._logger.debug(
                    f"通知事件涉及黑名单用户 {candidate}（字段 {field_name}），已丢弃"
                )
                return True
        return False

    def _is_notice_type_enabled(
        self,
        notice_type: str,
        sub_type: str,
        notice_config: QQNoticeConfig,
    ) -> bool:
        """仅按事件类型判断开关是否放行。

        Args:
            notice_type: 通知事件主类型。
            sub_type: 通知事件子类型；无子类型时为空字符串。
            notice_config: 当前生效的通知事件配置。

        Returns:
            bool: 该类型是否启用。
        """
        if not notice_config.enabled:
            return False

        if notice_type == "notify":
            if sub_type == "poke":
                return notice_config.enable_poke
            if sub_type == "group_name":
                return notice_config.enable_group_name
            if sub_type == "input_status":
                return notice_config.forward_input_status
            if sub_type in {"title", "profile_like"}:
                return True
            # notify 下的其它子类型（如输入状态 input_status）默认不传递
            return False

        field_name = self._NOTICE_TYPE_FIELDS.get(notice_type)
        if field_name is None:
            # 未在配置中列出的通知类型默认不传递
            return False
        return bool(getattr(notice_config, field_name))
