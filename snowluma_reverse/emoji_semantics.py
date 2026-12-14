"""表情语义检索：把「开心」「赞同」这类中文情绪词映射到 QQ 表情 ID。

设计要点：
- 只在 ``ALL_SEMANTICS``（聊天表情 182 条 + 回应专用 4 条）里检索，不碰完整映射表，
  避免模型拿到没有语义说明的 ID 后瞎猜用途。
- 排序按「表情名精确命中」优先于「情绪标签命中」：直接叫「吃瓜」的 271
  必须排在标签里含「吃瓜」的 89（西瓜）前面。
- 索引是模块级惰性构建的，一次构建反复使用。

名字来源有两处：``QQ_FACE_DESCRIPTIONS``（权威表情表）优先，
回应专用表情（如 12951「祝」）不在那张表里，退回语义表自带的 ``name`` 字段。
"""

from __future__ import annotations

import unicodedata
from typing import Dict, List, Optional, Sequence, Tuple

from .data.face_semantics import ALL_SEMANTICS, REACTION_EXTRA_SEMANTICS, build_keyword_index
from .data.faces import QQ_FACE_DESCRIPTIONS

_KEYWORD_INDEX: Optional[Dict[str, List[str]]] = None

# 评分权重：名称精确 > 标签精确 > 名称包含 > 标签包含 > 描述包含
_W_NAME_EXACT = 200
_W_TAG_EXACT = 100
_W_NAME_PART = 60
_W_TAG_PART = 30
_W_DESC_PART = 20

#: 码位启发式的下界。传统表情 ID 都小于 512，0x2000 以下不可能是符号表情。
_MIN_SYMBOL_CODEPOINT = 0x2000
_MAX_CODEPOINT = 0x10FFFF


def _keyword_index() -> Dict[str, List[str]]:
    global _KEYWORD_INDEX
    if _KEYWORD_INDEX is None:
        _KEYWORD_INDEX = build_keyword_index()
    return _KEYWORD_INDEX


def _tags_of(meta: object) -> List[str]:
    """从语义表条目里安全取出 tags（避免 dict.get 返回 object 的类型噪音）。"""
    if not isinstance(meta, dict):
        return []
    raw = meta.get("tags")
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw]


def _desc_of(meta: object) -> str:
    if not isinstance(meta, dict):
        return ""
    return str(meta.get("description") or "")


def emoji_display_name(emoji_id: str) -> str:
    """取表情的展示名：权威表情表 → 语义表 ``name`` → 字符表情本身。

    Args:
        emoji_id: 表情 ID 字符串（传统表情 ID 或字符表情的十进制码位）。

    Returns:
        str: 展示名；三处都取不到时返回空字符串，由调用方决定兜底文案。
    """

    key = str(emoji_id or "").strip()
    if not key:
        return ""
    name = QQ_FACE_DESCRIPTIONS.get(key)
    if name:
        return name
    meta = ALL_SEMANTICS.get(key)
    if isinstance(meta, dict):
        meta_name = str(meta.get("name") or "").strip()
        if meta_name:
            return meta_name
    code = _codepoint_of_symbol(key)
    return chr(code) if code is not None else ""


def _codepoint_of_symbol(emoji_id: str) -> Optional[int]:
    """把「字符表情」的十进制码位解析回码点；不是字符表情时返回 ``None``。

    字符/符号类表情的回应 ID 就是它的 Unicode 十进制码位（㊗ = U+3297 = 12951）。
    判据三条：十进制整数、``>= 0x2000``、字符类别为 ``So``（Symbol, other）。
    这样既能放过 😀 ✅ ㊗ 这类，又能挡住 ``400`` 这种不存在的表情 ID、
    CJK 字母（``Lo``，如「赞」U+8D5E）与未分配码位（``Cn``）。
    """

    key = str(emoji_id or "").strip()
    if not key.isdigit():
        return None
    code = int(key)
    if code < _MIN_SYMBOL_CODEPOINT or code > _MAX_CODEPOINT:
        return None
    if 0xD800 <= code <= 0xDFFF:  # 代理区，chr() 会抛 ValueError
        return None
    if unicodedata.category(chr(code)) != "So":
        return None
    return code


def _codepoint_description(code: int) -> str:
    """给码位表情生成一句描述。用 Unicode 官方名，不编中文含义。"""

    try:
        name = unicodedata.name(chr(code))
    except ValueError:
        name = ""
    pretty = name.replace("_", " ").title() if name else "字符符号"
    return f"{pretty}（U+{code:04X}）"


def _emoji_sort_key(emoji_id: str) -> Tuple[int, int]:
    try:
        return (0, int(emoji_id))
    except (TypeError, ValueError):
        return (1, 0)


def search_emojis(keyword: str, limit: int = 5) -> List[Dict[str, object]]:
    """按中文关键词检索表情，返回 ``[{id, name, description, tags, score}]``。

    返回空列表表示没有匹配项，调用方应提示模型换个说法重试。
    """
    query = str(keyword or "").strip()
    if not query:
        return []

    # 直接查一个 emoji 字符（😀 / ㊗️）→ 按码位原样返回，省得让模型猜 ID。
    direct = query.rstrip("\ufe0f")
    if len(direct) == 1:
        code = _codepoint_of_symbol(str(ord(direct)))
        if code is not None:
            return [
                {
                    "id": str(code),
                    "name": chr(code),
                    "description": _codepoint_description(code),
                    "tags": [],
                    "score": _W_NAME_EXACT,
                }
            ]

    index = _keyword_index()
    scores: Dict[str, int] = {}

    def bump(emoji_id: str, weight: int) -> None:
        if emoji_id in ALL_SEMANTICS:
            scores[emoji_id] = scores.get(emoji_id, 0) + weight

    # 1) 表情名精确命中（如「吃瓜」直接对应 271）
    for emoji_id in ALL_SEMANTICS:
        if emoji_display_name(emoji_id) == query:
            bump(emoji_id, _W_NAME_EXACT)

    # 2) 情绪标签精确命中
    for emoji_id in index.get(query, []):
        bump(emoji_id, _W_TAG_EXACT)

    # 3) 表情名包含查询词
    for emoji_id in ALL_SEMANTICS:
        name = emoji_display_name(emoji_id)
        if query in name and name != query:
            bump(emoji_id, _W_NAME_PART)

    # 4) 标签包含查询词，或查询词包含标签（如查「很无语」命中标签「无语」）
    for tag, emoji_ids in index.items():
        if tag == query:
            continue
        if query in tag or tag in query:
            for emoji_id in emoji_ids:
                bump(emoji_id, _W_TAG_PART)

    # 5) 描述包含查询词
    for emoji_id in ALL_SEMANTICS:
        description = _desc_of(ALL_SEMANTICS[emoji_id])
        if query in description:
            bump(emoji_id, _W_DESC_PART)

    ordered = sorted(scores.items(), key=lambda item: (-item[1], _emoji_sort_key(item[0])))
    max_results = max(1, int(limit))
    results: List[Dict[str, object]] = []
    for emoji_id, score in ordered[:max_results]:
        meta = ALL_SEMANTICS.get(emoji_id)
        results.append(
            {
                "id": emoji_id,
                "name": emoji_display_name(emoji_id),
                "description": _desc_of(meta),
                "tags": _tags_of(meta),
                "score": score,
            }
        )
    return results


def describe_emoji(emoji_id: str) -> Optional[Dict[str, object]]:
    """取单个表情的语义信息；语义表之外，字符表情按码位补一条。"""
    key = str(emoji_id or "").strip()
    meta = ALL_SEMANTICS.get(key)
    if meta is None:
        code = _codepoint_of_symbol(key)
        if code is None:
            return None
        return {
            "id": key,
            "name": chr(code),
            "description": _codepoint_description(code),
            "tags": [],
            "score": _W_TAG_EXACT,
        }
    return {
        "id": key,
        "name": emoji_display_name(key),
        "description": _desc_of(meta),
        "tags": _tags_of(meta),
        "score": _W_TAG_EXACT,
    }


def is_known_emoji(emoji_id: str) -> bool:
    """表情 ID 是否贴得出去。

    三种来源：权威表情表（传统表情）、回应专用表（如 12951 祝）、
    以及可解析为字符表情的 Unicode 码位（😀 ✅ ㊗ 这类，ID 就是码位十进制）。
    """
    key = str(emoji_id or "").strip()
    if key in QQ_FACE_DESCRIPTIONS or key in REACTION_EXTRA_SEMANTICS:
        return True
    return _codepoint_of_symbol(key) is not None


def format_hints(results: Sequence[Dict[str, object]]) -> str:
    """把检索结果排成一行提示文本，供工具返回给模型直接引用。"""
    parts = []
    for item in results:
        parts.append(f"{item['id']}={item['name']}({item['description']})")
    return "、".join(parts)
