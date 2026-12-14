"""用户可控文本的清洗（昵称、群名片、群名）。

QQ 的昵称、群名片、群名都是群成员能随时改的，会被拼进通知文本再喂给模型。
不清理的话：一个带换行的昵称就能在 prompt 里伪造一行「系统事件」，
超长昵称能吃满上下文，双向控制符能把后面的文字显示顺序颠倒。

只做三件事：去控制/零宽/双向控制字符、压缩空白、按字符限长。
emoji 组合序列要用的 ZWJ 与变体选择符保持原样，别把人家昵称里的表情拆散。
"""

from __future__ import annotations

import re

#: 展示名最大长度（按字符计）。QQ 昵称上限约 36 字，64 留足余量。
DEFAULT_DISPLAY_NAME_LIMIT = 64

#: 需要剔除的字符：
#: - C0/C1 控制符（含换行、制表、转义，可用于伪造 prompt 里的分行结构）
#: - 零宽空格/零宽非连接符、双向控制符（可让显示顺序与实际字符顺序不一致）
#: - BOM/零宽不断行空格
#: 保留 U+200D（ZWJ）与 U+FE0F 等变体选择符：emoji 组合序列依赖它们。
_STRIP_PATTERN = re.compile(
    "[\x00-\x1f\x7f-\x9f\u200b\u200c\u200e\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]"
)
_WHITESPACE_PATTERN = re.compile(r"\s+")


def sanitize_display_name(value: object, *, limit: int = DEFAULT_DISPLAY_NAME_LIMIT) -> str:
    """清洗一个展示名，返回可直接拼进 prompt 的文本。

    Args:
        value: 原始展示名（来自群名片、昵称、群名等用户可控字段）。
        limit: 最大字符数；超出时截断并补省略号。``<= 0`` 表示不限长。

    Returns:
        str: 清洗后的展示名；清洗后为空时返回空字符串，由调用方决定兜底文案。
    """

    text = str(value if value is not None else "")
    text = _STRIP_PATTERN.sub("", text)
    # \s 已经包含 \u3000（全角空格）与 \u2028/\u2029，顺手压成单个半角空格。
    text = _WHITESPACE_PATTERN.sub(" ", text).strip()
    if not text:
        return ""
    if limit > 0 and len(text) > limit:
        text = text[: max(1, limit - 1)].rstrip() + "…"
    return text
