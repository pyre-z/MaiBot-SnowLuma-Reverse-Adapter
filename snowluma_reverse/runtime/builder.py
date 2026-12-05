"""运行时组件构建器。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Awaitable, Callable, Coroutine

from ..protocol.inbound import QQInboundCodec
from ..protocol.notice import QQNoticeCodec
from ..protocol.request import QQRequestCodec
from ..protocol.outbound import QQOutboundCodec
from ..config import QQPluginSettings
from ..filters import QQNoticeFilter, QQRegexFilter
from .heartbeat import QQHeartbeatMonitor
from ..profile import ProfileState
from .state import QQRuntimeStateManager
from ..services import (
    QQActionService,
    QQBanStateStore,
    QQBanTracker,
    QQOfficialBotGuard,
    QQQueryService,
)
from ..transport import QQTransportServer
from .bundle import QQRuntimeBundle


class QQRuntimeBuilder:
    """按固定依赖图构建运行时组件。"""

    def __init__(self, gateway_capability: Any, logger: Any, gateway_name: str, data_dir: Any = None) -> None:
        """初始化运行时构建器。

        Args:
            gateway_capability: SDK 提供的消息网关能力对象。
            logger: 插件日志对象。
            gateway_name: 当前消息网关名称。
        """
        self._gateway_capability = gateway_capability
        self._logger = logger
        self._gateway_name = gateway_name
        self._data_dir = Path(str(data_dir)) if data_dir else None

    def build(
        self,
        on_connection_opened: Callable[[], Coroutine[Any, Any, None]],
        on_connection_closed: Callable[[], Coroutine[Any, Any, None]],
        on_payload: Callable[[dict[str, Any]], Coroutine[Any, Any, None]],
        on_natural_lift: Callable[[dict[str, Any]], Awaitable[None]],
        on_heartbeat_timeout: Callable[[str], Awaitable[None]],
        profile_state: ProfileState,
        load_settings: Callable[[], QQPluginSettings],
    ) -> QQRuntimeBundle:
        """创建一套完整的运行时组件。

        Args:
            on_connection_opened: 连接建立回调。
            on_connection_closed: 连接断开回调。
            on_payload: 非 echo 载荷回调。
            on_natural_lift: 自然解除禁言回调。
            on_heartbeat_timeout: 心跳超时回调。
            profile_state: 当前连接的客户端画像容器。
            load_settings: 返回当前生效插件配置的回调。

        Returns:
            QQRuntimeBundle: 已完成依赖注入的运行时组件集合。
        """
        notice_filter = QQNoticeFilter(self._logger)
        regex_filter = QQRegexFilter(self._logger)
        transport = QQTransportServer(
            self._logger,
            on_connection_opened,
            on_connection_closed,
            on_payload,
        )
        action_service = QQActionService(self._logger, transport, profile_state)
        query_service = QQQueryService(action_service, self._logger)
        ban_state_path = (
            self._data_dir / "napcat_adapter" / "ban_state.json" if self._data_dir is not None else None
        )
        ban_state_store = QQBanStateStore(self._logger, storage_path=ban_state_path)
        if ban_state_path is not None:
            self._logger.info(f"禁言状态存储路径: {ban_state_path}")
        inbound_codec = QQInboundCodec(self._logger, query_service, profile_state, load_settings)
        notice_codec = QQNoticeCodec(self._logger, query_service)
        request_codec = QQRequestCodec(self._logger, query_service)
        runtime_state = QQRuntimeStateManager(
            gateway_capability=self._gateway_capability,
            logger=self._logger,
            gateway_name=self._gateway_name,
        )
        ban_tracker = QQBanTracker(
            logger=self._logger,
            query_service=query_service,
            on_natural_lift=on_natural_lift,
            state_store=ban_state_store,
        )
        heartbeat_monitor = QQHeartbeatMonitor(
            logger=self._logger,
            on_timeout=on_heartbeat_timeout,
        )
        official_bot_guard = QQOfficialBotGuard(self._logger, query_service)
        outbound_codec = QQOutboundCodec(
            profile_state,
            enable_text_face_conversion=lambda: load_settings().plugin.enable_text_face_conversion,
            enable_text_face_token=lambda: load_settings().plugin.enable_text_face_token,
            enable_text_face_name_token=lambda: load_settings().plugin.enable_text_face_name_token,
            enable_pangu_spacing=lambda: load_settings().plugin.enable_pangu_spacing,
            enable_pangu_spacing_digits=lambda: load_settings().plugin.enable_pangu_spacing_digits,
            enable_trailing_punctuation_strip=lambda: load_settings().plugin.enable_trailing_punctuation_strip,
            enable_private_at_strip=lambda: load_settings().plugin.enable_private_at_strip,
            enable_text_at_conversion=lambda: load_settings().plugin.enable_text_at_conversion,
            get_group_members=query_service.get_group_member_list,
        )

        return QQRuntimeBundle(
            action_service=action_service,
            ban_state_store=ban_state_store,
            ban_tracker=ban_tracker,
            heartbeat_monitor=heartbeat_monitor,
            inbound_codec=inbound_codec,
            notice_codec=notice_codec,
            notice_filter=notice_filter,
            request_codec=request_codec,
            official_bot_guard=official_bot_guard,
            outbound_codec=outbound_codec,
            query_service=query_service,
            regex_filter=regex_filter,
            runtime_state=runtime_state,
            transport=transport,
            profile_state=profile_state,
        )
