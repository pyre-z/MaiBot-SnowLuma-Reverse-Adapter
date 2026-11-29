"""表情语义检索：把「开心」「赞同」这类中文情绪词映射到 QQ 表情 ID。

设计要点：
- 只在 ``FACE_SEMANTICS``（182 条带描述的表情）里检索，不碰完整映射表，
  避免模型拿到没有语义说明的 ID 后瞎猜用途。
- 排序按「表情名精确命中」优先于「情绪标签命中」：直接叫「吃瓜」的 271
  必须排在标签里含「吃瓜」的 89（西瓜）前面。
- 索引是模块级惰性构建的，一次构建反复使用。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple, cast

from .data.faces import QQ_FACE_DESCRIPTIONS
from .data.face_semantics import FACE_SEMANTICS, build_keyword_index

_KEYWORD_INDEX: Optional[Dict[str, List[str]]] = None

# 评分权重：名称精确 > 标签精确 > 名称包含 > 标签包含 > 描述包含
_W_NAME_EXACT = 200
_W_TAG_EXACT = 100
_W_NAME_PART = 60
_W_TAG_PART = 30
_W_DESC_PART = 20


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

    index = _keyword_index()
    scores: Dict[str, int] = {}

    def bump(emoji_id: str, weight: int) -> None:
        if emoji_id in FACE_SEMANTICS:
            scores[emoji_id] = scores.get(emoji_id, 0) + weight

    # 1) 表情名精确命中（如「吃瓜」直接对应 271）
    for emoji_id in FACE_SEMANTICS:
        if QQ_FACE_DESCRIPTIONS.get(emoji_id, "") == query:
            bump(emoji_id, _W_NAME_EXACT)

    # 2) 情绪标签精确命中
    for emoji_id in index.get(query, []):
        bump(emoji_id, _W_TAG_EXACT)

    # 3) 表情名包含查询词
    for emoji_id in FACE_SEMANTICS:
        name = QQ_FACE_DESCRIPTIONS.get(emoji_id, "")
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
    for emoji_id in FACE_SEMANTICS:
        description = _desc_of(FACE_SEMANTICS[emoji_id])
        if query in description:
            bump(emoji_id, _W_DESC_PART)

    ordered = sorted(scores.items(), key=lambda item: (-item[1], _emoji_sort_key(item[0])))
    max_results = max(1, int(limit))
    results: List[Dict[str, object]] = []
    for emoji_id, score in ordered[:max_results]:
        meta = FACE_SEMANTICS.get(emoji_id)
        results.append(
            {
                "id": emoji_id,
                "name": QQ_FACE_DESCRIPTIONS.get(emoji_id, ""),
                "description": _desc_of(meta),
                "tags": _tags_of(meta),
                "score": score,
            }
        )
    return results


def describe_emoji(emoji_id: str) -> Optional[Dict[str, object]]:
    """取单个表情的语义信息；仅当它在 FACE_SEMANTICS 内才返回。"""
    key = str(emoji_id or "").strip()
    meta = FACE_SEMANTICS.get(key)
    if meta is None:
        return None
    return {
        "id": key,
        "name": QQ_FACE_DESCRIPTIONS.get(key, ""),
        "description": _desc_of(meta),
        "tags": _tags_of(meta),
        "score": _W_TAG_EXACT,
    }


def is_known_emoji(emoji_id: str) -> bool:
    """表情 ID 是否在完整映射表中存在（含无描述的表情）。"""
    return str(emoji_id or "").strip() in QQ_FACE_DESCRIPTIONS


def format_hints(results: Sequence[Dict[str, object]]) -> str:
    """把检索结果排成一行提示文本，供工具返回给模型直接引用。"""
    parts = []
    for item in results:
        parts.append(f"{item['id']}={item['name']}({item['description']})")
    return "、".join(parts)
