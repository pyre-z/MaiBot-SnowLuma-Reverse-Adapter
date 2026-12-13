"""SnowLuma 专属 QZone API 端点。

仅 SnowLuma 客户端实现了 QZone 系列动作；画像能力位
``supports_qzone`` 不满足时，这些 API 显式报错而不是静默降级，
调用方（如 ai_draw 等插件）能准确感知当前连接的能力边界。

只读接口（说说列表 / 好友动态 / 说说详情）与互动接口（点赞 / 取消点赞 / 评论）
走「软失败」：对方把空间设成保密时 QQ 返回 ``-10031``，说说被删时点赞/评论返回
``-10052`` —— 这些都是正常业务结果而非插件异常，所以把原始失败响应交给调用方
判定（``status=failed`` / ``retcode`` 非 0），不抛异常——否则宿主插件运行时会为
每一次隐私拦截或内容失效打一条 ERRO + traceback。
发布（``send_qzone_msg``）与删除（``delete_qzone_msg``）仍然抛异常：这两类失败
必须让调用方明确感知，不能有「以为发了/删了」的空间。
"""

from __future__ import annotations

from typing import Any, Dict

from maibot_sdk import API

from .support import QQApiParamsInput, QQApiSupportMixin


class QQQzoneApiMixin(QQApiSupportMixin):
    """QZone 相关 API（SnowLuma 画像限定）。"""

    def _ensure_qzone_supported(self) -> None:
        """校验当前连接画像支持 QZone API。

        Raises:
            RuntimeError: 当当前 client_type 不支持 QZone 时抛出。
        """
        runtime_bundle = self._require_runtime_bundle()
        if not runtime_bundle.profile.supports_qzone:
            raise RuntimeError(
                f"当前 client_type={runtime_bundle.profile.client_type} 不支持 QZone API；"
                "该能力仅在连接 SnowLuma 客户端时可用"
            )

    @API(
        "adapter.napcat.qzone.get_qzone_msg_list",
        description="获取 QQ 空间说说列表",
        version="1",
        public=True,
    )
    async def api_get_qzone_msg_list(self, params: QQApiParamsInput = None) -> Dict[str, Any]:
        """调用对端的 ``get_qzone_msg_list`` 动作。

        对方空间保密时对端返回 ``code=-10031``：这里把失败响应原样返回，
        由调用方按 ``status`` / ``retcode`` 判定（如记为不可读并跳过），
        不抛异常。

        Args:
            params: 传递给对端的动作参数字典；具体字段请参考对端文档。

        Returns:
            Dict[str, Any]: 对端返回的原始响应字典，可能是失败响应。
        """
        self._ensure_qzone_supported()
        return await self._call_napcat_action_soft("get_qzone_msg_list", params)

    @API(
        "adapter.napcat.qzone.get_qzone_feeds",
        description="获取 QQ 空间好友动态",
        version="1",
        public=True,
    )
    async def api_get_qzone_feeds(self, params: QQApiParamsInput = None) -> Dict[str, Any]:
        """调用对端的 ``get_qzone_feeds`` 动作。

        好友动态受 QQ 限流（``-10000/-10001``）时有发生，属于可重试的业务
        失败：失败响应原样返回，由调用方判定，不抛异常。

        Args:
            params: 传递给对端的动作参数字典；具体字段请参考对端文档。

        Returns:
            Dict[str, Any]: 对端返回的原始响应字典，可能是失败响应。
        """
        self._ensure_qzone_supported()
        return await self._call_napcat_action_soft("get_qzone_feeds", params)

    @API(
        "adapter.napcat.qzone.send_qzone_msg",
        description="发表 QQ 空间说说",
        version="1",
        public=True,
    )
    async def api_send_qzone_msg(self, params: QQApiParamsInput = None) -> Dict[str, Any]:
        """调用对端的 ``send_qzone_msg`` 动作。

        发布失败必须让调用方明确感知（不能出现「以为发了」），因此这里保持
        严格模式：对端返回失败就抛 ``RuntimeError``。

        Args:
            params: 传递给对端的动作参数字典；具体字段请参考对端文档。

        Returns:
            Dict[str, Any]: 对端返回的原始响应字典。
        """
        self._ensure_qzone_supported()
        return await self._call_napcat_action("send_qzone_msg", params)

    @API(
        "adapter.napcat.qzone.delete_qzone_msg",
        description="删除 QQ 空间说说",
        version="1",
        public=True,
    )
    async def api_delete_qzone_msg(self, params: QQApiParamsInput = None) -> Dict[str, Any]:
        """调用对端的 ``delete_qzone_msg`` 动作。

        Args:
            params: 传递给对端的动作参数字典；具体字段请参考对端文档。

        Returns:
            Dict[str, Any]: 对端返回的原始响应字典。
        """
        self._ensure_qzone_supported()
        return await self._call_napcat_action("delete_qzone_msg", params)

    @API(
        "adapter.napcat.qzone.like_qzone", description="点赞 QQ 空间说说", version="1", public=True
    )
    async def api_like_qzone(self, params: QQApiParamsInput = None) -> Dict[str, Any]:
        """调用对端的 ``like_qzone`` 动作。

        点赞失败多是说说已被删除 / 权限收紧，属于业务结果：
        失败响应原样返回给调用方判定，不抛异常。

        Args:
            params: 传递给对端的动作参数字典；具体字段请参考对端文档。

        Returns:
            Dict[str, Any]: 对端返回的原始响应字典，可能是失败响应。
        """
        self._ensure_qzone_supported()
        return await self._call_napcat_action_soft("like_qzone", params)

    @API(
        "adapter.napcat.qzone.unlike_qzone",
        description="取消点赞 QQ 空间说说",
        version="1",
        public=True,
    )
    async def api_unlike_qzone(self, params: QQApiParamsInput = None) -> Dict[str, Any]:
        """调用对端的 ``unlike_qzone`` 动作。

        取消点赞同样是幂等业务：目标不存在时失败响应原样返回，不抛异常。

        Args:
            params: 传递给对端的动作参数字典；具体字段请参考对端文档。

        Returns:
            Dict[str, Any]: 对端返回的原始响应字典，可能是失败响应。
        """
        self._ensure_qzone_supported()
        return await self._call_napcat_action_soft("unlike_qzone", params)

    @API(
        "adapter.napcat.qzone.comment_qzone",
        description="评论 QQ 空间说说",
        version="1",
        public=True,
    )
    async def api_comment_qzone(self, params: QQApiParamsInput = None) -> Dict[str, Any]:
        """调用对端的 ``comment_qzone`` 动作。

        评论最常见的失败是说说已被删除（``-10052``）或权限收紧，属于业务结果
        而非插件故障：失败响应原样返回给调用方判定（记录失败并继续），不抛异常。

        Args:
            params: 传递给对端的动作参数字典；具体字段请参考对端文档。

        Returns:
            Dict[str, Any]: 对端返回的原始响应字典，可能是失败响应。
        """
        self._ensure_qzone_supported()
        return await self._call_napcat_action_soft("comment_qzone", params)

    @API(
        "adapter.napcat.qzone.get_qzone_msg_detail",
        description="获取 QQ 空间说说详情",
        version="1",
        public=True,
    )
    async def api_get_qzone_msg_detail(self, params: QQApiParamsInput = None) -> Dict[str, Any]:
        """调用对端的 ``get_qzone_msg_detail`` 动作。

        与说说列表同属只读接口：说说被删、权限收紧时对端返回业务失败，
        失败响应原样返回给调用方判定，不抛异常。

        Args:
            params: 动作参数字典；通常必填说说标识，由对端动作透传校验。

        Returns:
            Dict[str, Any]: 对端返回的原始响应字典，可能是失败响应。
        """
        self._ensure_qzone_supported()
        return await self._call_napcat_action_soft("get_qzone_msg_detail", params)
