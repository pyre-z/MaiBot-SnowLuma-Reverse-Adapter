"""申请事件文本渲染器（好友申请 / 入群申请）。"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Mapping

DisplayNameResolver = Callable[[str, str, str], Awaitable[str]]


class QQRequestTextRenderer:
    """根据 ``post_type=request`` 载荷生成可读文本。

    与通知（notice）分开维护：申请事件是 OneBot 的另一条通道，载荷里没有
    ``notice_type``，只有 ``request_type`` / ``flag`` / ``comment``。

    文本刻意保持信息完整 —— 审批类决策依赖「谁、因为什么、要做什么」，
    形容词和寒暄都不能代替这些事实。
    """

    async def build_request_text(
        self,
        payload: Mapping[str, Any],
        resolve_display_name: DisplayNameResolver,
        self_id: str = "",
    ) -> str:
        """根据申请事件生成可读文本。

        Args:
            payload: 原始 request 事件。
            resolve_display_name: 展示名解析回调，签名为 ``(group_id, user_id, default)``。
            self_id: 当前机器人账号 ID。

        Returns:
            str: 生成的可读申请文本；返回空字符串表示无需注入。
        """
        request_type = str(payload.get("request_type") or "").strip()
        if request_type == "friend":
            return await self._build_friend_request_text(payload, resolve_display_name)
        if request_type == "group":
            return await self._build_group_request_text(payload, resolve_display_name, self_id)
        return ""

    async def _build_friend_request_text(
        self,
        payload: Mapping[str, Any],
        resolve_display_name: DisplayNameResolver,
    ) -> str:
        """构造好友申请文本。"""
        user_id = str(payload.get("user_id") or "").strip()
        if not user_id:
            return ""

        comment = str(payload.get("comment") or "").strip()
        name = await resolve_display_name("", user_id, "QQ用户")
        # 陌生申请人常常查不到昵称，回调会退回 QQ 号；此时不要渲染成「123（123）」。
        label = user_id if not name or name == user_id else f"{name}（{user_id}）"
        suffix = f"：{comment}" if comment else "（无验证消息）"
        return f"[申请-好友] {label} 申请添加你为好友{suffix}"

    async def _build_group_request_text(
        self,
        payload: Mapping[str, Any],
        resolve_display_name: DisplayNameResolver,
        self_id: str,
    ) -> str:
        """构造入群申请 / 群邀请文本。

        两种语义必须区分清楚，否则模型会把「被邀请进群」当成「有人申请进群」：
        ``sub_type=add`` 是有人申请加入本群（需要审批），
        ``sub_type=invite`` 是本号被邀请加入别人的群（邀请方是动作发起人）。
        """
        group_id = str(payload.get("group_id") or "").strip()
        user_id = str(payload.get("user_id") or "").strip()
        if not group_id or not user_id:
            return ""

        sub_type = str(payload.get("sub_type") or "add").strip()
        comment = str(payload.get("comment") or "").strip()
        suffix = f"：{comment}" if comment else "（无附言）"
        group_label = f"群 {group_id}"

        if sub_type == "invite":
            invited_id = str(payload.get("invited_id") or "").strip()
            inviter = await resolve_display_name("", user_id, "QQ用户")
            inviter_label = user_id if not inviter or inviter == user_id else f"{inviter}（{user_id}）"
            # 只有邀请本号时才用「邀请你」，其余（他人之间的邀请）按第三方描述。
            if invited_id and self_id and invited_id == self_id:
                return f"[申请-入群邀请] {inviter_label} 邀请你加入 {group_label}{suffix}"
            invitee = await resolve_display_name("", invited_id, "QQ用户") if invited_id else "某用户"
            invitee_label = invited_id if not invitee or invitee == invited_id else f"{invitee}（{invited_id}）"
            return f"[申请-入群邀请] {inviter_label} 邀请 {invitee_label} 加入 {group_label}{suffix}"

        # 默认按「申请加群」处理：这是最常见、也是唯一需要审批语义的分支。
        applicant = await resolve_display_name(group_id, user_id, "QQ用户")
        applicant_label = user_id if not applicant or applicant == user_id else f"{applicant}（{user_id}）"
        return f"[申请-入群] {applicant_label} 申请加入 {group_label}{suffix}"
