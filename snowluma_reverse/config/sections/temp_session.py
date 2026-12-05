"""群临时会话（陌生人私聊）相关配置。"""

from __future__ import annotations

from typing import ClassVar

from maibot_sdk import Field, PluginConfigBase

from ..base import _schema_i18n


class QQTempSessionConfig(PluginConfigBase):
    """群临时会话行为配置。

    QQ 允许群成员从群聊发起临时会话（非好友私聊）。适配器需要把来源群带回出站
    参数，否则 QQ 会按好友私聊处理并返回「请先添加对方为好友」。
    """

    __ui_label__: ClassVar[str] = "临时会话"
    __ui_order__: ClassVar[int] = 7

    enabled: bool = Field(
        default=True,
        description="是否允许通过群临时会话通道回复。",
        json_schema_extra={
            "hint": (
                "关闭后临时会话的入站消息仍会记录，但回复会退回普通好友私聊通道；"
                "非好友会被 QQ 拒绝。"
            ),
            "i18n": _schema_i18n(
                label_en="Enable temp-session replies",
                label_ja="一時セッション返信を有効化",
                hint_en=(
                    "When disabled, replies fall back to the friend private channel and "
                    "will be rejected by QQ for non-friends."
                ),
                hint_ja=(
                    "無効にすると返信は友達個人チャット経路に戻り、"
                    "友達以外は QQ に拒否されます。"
                ),
            ),
            "label": "启用临时会话回复",
            "order": 0,
        },
    )

    inject_prompt: bool = Field(
        default=True,
        description="是否在提示词中说明这是来自某个群的临时会话。",
        json_schema_extra={
            "hint": (
                "开启后 Planner 会收到一条系统提示，说明对方是哪个群的谁、是否已是好友，"
                "避免把陌生人临时会话当成熟人私聊。"
            ),
            "i18n": _schema_i18n(
                label_en="Inject temp-session prompt",
                label_ja="一時セッションのプロンプトを注入",
                hint_en=(
                    "Planner receives a system note describing the source group, the speaker "
                    "and whether they are already a friend."
                ),
                hint_ja=(
                    "Planner に、どのグループの誰からの一時セッションか、友達かどうかを伝えます。"
                ),
            ),
            "label": "注入临时会话提示词",
            "order": 1,
        },
    )

    rename_stream: bool = Field(
        default=True,
        description="是否把 WebUI 聊天流名称改成「[临时]昵称（来自群名）」格式。",
        json_schema_extra={
            "hint": (
                "只影响 WebUI 展示名称；会话 ID 与消息记录不变，好友私聊不会受影响。"
            ),
            "i18n": _schema_i18n(
                label_en="Rename temp-session stream",
                label_ja="一時セッションの表示名を変更",
                hint_en=(
                    "Only changes the WebUI display name; session ID and history stay the same, "
                    "friend chats are untouched."
                ),
                hint_ja=(
                    "WebUI の表示名のみ変更します。セッション ID と履歴は変わりません。"
                ),
            ),
            "label": "重命名临时会话聊天流",
            "order": 2,
        },
    )

    prompt_template: str = Field(
        default=(
            "【临时会话】对方（{nickname}，QQ {user_id}）是从群「{group_name}」"
            "私聊找你的，不是好友{friend_state}。"
            "临时会话是对方主动发起的单向窗口：你能回，但不能主动去找他；"
            "对方收不到你群里的发言，也不在你好友列表里。"
            "别把他当熟人套近乎，也别追问隐私；有事说事，回完就停。"
            "还有两点硬限制，别试着调这些工具："
            "一是不能给消息贴表情回应——QQ 的私聊消息不支持表情回应，"
            "调了会直接报「emoji reactions are not supported on private messages」；"
            "二是戳一戳只对已经是好友的人生效，对方不是好友时要么被 QQ 拒绝，"
            "要么因为带了来源群号变成在「{group_name}」群里戳人、惊动整个群。"
            "想表达情绪就用语气、文字或表情符号本身。"
        ),
        description="临时会话提示词模板，可用占位符 {nickname} {user_id} {group_id} {group_name} {friend_state}。",
        json_schema_extra={
            "hint": "占位符写错会原样保留，不影响其他内容；如需整段改写，直接替换模板即可。",
            "i18n": _schema_i18n(
                label_en="Prompt template",
                label_ja="プロンプトテンプレート",
                hint_en=(
                    "Available placeholders: {nickname} {user_id} {group_id} {group_name} {friend_state}."
                ),
                hint_ja=(
                    "使用可能なプレースホルダー: {nickname} {user_id} {group_id} {group_name} {friend_state}。"
                ),
            ),
            "label": "提示词模板",
            "order": 3,
            "multiline": True,
        },
    )

    friend_state_text: str = Field(
        default="（你和他还不是好友，这是群临时会话通道）",
        description="非好友时的补充说明。",
        json_schema_extra={
            "hint": "已是好友时该字段不出现，改由 friend_state_text_known 填在模板对应位置。",
            "i18n": _schema_i18n(
                label_en="Non-friend note",
                label_ja="友達でない場合の補足",
                hint_en="Shown for non-friends; use the known-friend field for friends.",
                hint_ja="友達でない場合に表示されます。",
            ),
            "label": "非好友补充说明",
            "order": 4,
        },
    )

    friend_state_text_known: str = Field(
        default="（你们已经是好友，这条只是从群里点开的临时会话）",
        description="已是好友时的补充说明。",
        json_schema_extra={
            "hint": "好友判断依赖 QQ 好友列表；列表缓存失效时会按非好友处理，宁严勿宽。",
            "i18n": _schema_i18n(
                label_en="Known-friend note",
                label_ja="友達の場合の補足",
                hint_en="Shown when the speaker is already a friend.",
                hint_ja="すでに友達の場合に表示されます。",
            ),
            "label": "好友补充说明",
            "order": 5,
        },
    )

    stream_name_template: str = Field(
        default="[临时]{nickname}（来自{group_name}）",
        description="WebUI 聊天流显示名称模板，可用占位符 {nickname} {user_id} {group_id} {group_name}。",
        json_schema_extra={
            "hint": "群名取不到时会退化成群号；昵称取不到时退化成 QQ 号。",
            "i18n": _schema_i18n(
                label_en="Stream name template",
                label_ja="セッション表示名テンプレート",
                hint_en="Placeholders: {nickname} {user_id} {group_id} {group_name}.",
                hint_ja="プレースホルダー: {nickname} {user_id} {group_id} {group_name}。",
            ),
            "label": "聊天流名称模板",
            "order": 6,
        },
    )
