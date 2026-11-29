"""表情语义检索与 react_emoji 关键词分支的测试。"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List

import pytest

from snowluma_reverse.data.face_semantics import FACE_SEMANTICS, build_keyword_index
from snowluma_reverse.data.faces import QQ_FACE_DESCRIPTIONS
from snowluma_reverse.emoji_semantics import (
    describe_emoji,
    format_hints,
    is_known_emoji,
    search_emojis,
)


def test_face_semantics_ids_all_exist_in_authoritative_table():
    """语义表里的每个 ID 都必须在权威表情表里，否则会显示错名字。"""
    unknown = [eid for eid in FACE_SEMANTICS if eid not in QQ_FACE_DESCRIPTIONS]
    assert unknown == [], f"语义表含未知 ID: {unknown}"


def test_face_semantics_has_descriptions():
    """每条语义都应有非空描述和至少一个标签。"""
    for eid, meta in FACE_SEMANTICS.items():
        assert isinstance(meta, dict), eid
        assert str(meta.get("description") or "").strip(), f"{eid} 缺描述"
        assert meta.get("tags"), f"{eid} 缺标签"


def test_keyword_index_built_from_tags():
    index = build_keyword_index()
    assert index, "索引为空"
    assert "76" in index.get("赞同", []), "「赞同」应命中 76 赞"
    for tag, ids in index.items():
        assert ids, f"标签 {tag} 没有表情"
        for eid in ids:
            assert eid in FACE_SEMANTICS


@pytest.mark.parametrize(
    ("keyword", "expected_top"),
    [
        ("吃瓜", "271"),   # 名称精确优先于标签（89 西瓜的标签也含吃瓜）
        ("裂开", "357"),
        ("赞同", "76"),
        ("摸鱼", "285"),
        ("猪", "46"),
    ],
)
def test_search_name_exact_outranks_tag(keyword: str, expected_top: str):
    results = search_emojis(keyword, limit=5)
    assert results, f"「{keyword}」无结果"
    assert results[0]["id"] == expected_top, (
        f"「{keyword}」首个结果应为 {expected_top}，实际 {results[0]['id']}"
    )


def test_search_returns_expected_fields():
    results = search_emojis("赞同", limit=3)
    assert results
    for item in results:
        assert set(item) == {"id", "name", "description", "tags", "score"}
        assert isinstance(item["tags"], list)
        assert str(item["description"]).strip()


def test_search_respects_limit():
    assert len(search_emojis("开心", limit=1)) == 1
    assert len(search_emojis("开心", limit=10)) <= 10


def test_search_partial_phrase_matches():
    """「很无语」应能通过标签包含匹配到表情。"""
    results = search_emojis("很无语", limit=5)
    assert results, "部分短语匹配失败"


def test_search_empty_and_unknown():
    assert search_emojis("") == []
    assert search_emojis("   ") == []
    assert search_emojis("绝对不存在的词xyzq") == []


def test_describe_emoji_known_and_unknown():
    info = describe_emoji("76")
    assert info is not None
    assert info["name"] == "赞"
    assert "赞同" in info["tags"]
    assert describe_emoji("999999") is None
    assert describe_emoji("") is None


def test_is_known_emoji():
    assert is_known_emoji("76")
    assert not is_known_emoji("999999")
    assert not is_known_emoji("")


def test_format_hints_contains_id_name_desc():
    hints = format_hints(search_emojis("赞同", limit=2))
    assert "76=赞" in hints
    assert "(" in hints and ")" in hints


def test_search_scores_are_descending():
    results = search_emojis("开心", limit=10)
    scores = [item["score"] for item in results]
    assert scores == sorted(scores, reverse=True)


# ---------------------------------------------------------------------------
# react_emoji 工具：关键词分支不贴表情，只返回候选
# ---------------------------------------------------------------------------


class _StubQueryService:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    async def set_message_emoji_like(self, *, message_id: Any, emoji_id: Any, set_like: bool) -> None:
        self.calls.append({"message_id": message_id, "emoji_id": emoji_id, "set_like": set_like})


class _StubLogger:
    def __init__(self) -> None:
        self.messages: List[str] = []

    def info(self, message: str) -> None:
        self.messages.append(message)


class _StubCtx:
    def __init__(self) -> None:
        self.logger = _StubLogger()


class _Harness:
    """最小化 mixin 宿主，只提供 react_emoji 需要的依赖。"""

    def __init__(self) -> None:
        self.ctx = _StubCtx()
        self.query_service = _StubQueryService()

    def _require_query_service(self) -> _StubQueryService:
        return self.query_service

    def _normalize_message_id(self, value: Any, field: str = "message_id") -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError(f"{field} 不能为空")
        int(text)
        return text

    def _normalize_positive_int(self, value: Any, field: str = "value") -> int:
        number = int(str(value).strip())
        if number < 0 or number > 2147483647:
            raise ValueError(f"{field} 超出范围")
        return number


def _build_tool():
    """把 mixin 方法绑到 harness 上，得到可直接 await 的函数。"""
    from snowluma_reverse.tools import QQLlmToolsMixin

    harness = _Harness()
    bound_react = QQLlmToolsMixin.tool_react_emoji.__get__(harness, type(harness))
    bound_search = QQLlmToolsMixin.tool_emoji_search.__get__(harness, type(harness))
    return harness, bound_react, bound_search


def test_react_emoji_keyword_returns_candidates_without_reaction():
    harness, bound_react, _ = _build_tool()
    result = asyncio.run(bound_react(message_id="123456", emoji_id="赞同"))

    assert result["success"] is True
    assert result["keyword"] == "赞同"
    assert result["candidates"], "应返回候选"
    assert harness.query_service.calls == [], "关键词查询不应真的贴表情"


def test_react_emoji_numeric_id_actually_reacts():
    harness, bound_react, _ = _build_tool()
    result = asyncio.run(bound_react(message_id="123456", emoji_id="76"))

    assert result["success"] is True
    assert result["emoji_id"] == 76
    assert result["emoji_name"] == "赞"
    assert result["emoji_description"], "应带描述"
    assert harness.query_service.calls == [
        {"message_id": "123456", "emoji_id": 76, "set_like": True}
    ]


def test_react_emoji_unknown_numeric_id_is_rejected():
    harness, bound_react, _ = _build_tool()
    result = asyncio.run(bound_react(message_id="123456", emoji_id="999999"))

    assert result["success"] is False
    assert "不在已知表情表中" in result["error"]
    assert harness.query_service.calls == [], "未知 ID 不应下发到协议端"


def test_react_emoji_unknown_keyword_gives_suggestions():
    harness, bound_react, _ = _build_tool()
    result = asyncio.run(bound_react(message_id="123456", emoji_id="绝对不存在的词xyzq"))

    assert result["success"] is False
    assert "没找到" in result["error"]
    assert harness.query_service.calls == []


def test_react_emoji_negative_message_id_supported():
    """QQ 消息 ID 是有符号 int32，负数合法，不能被当成关键词。"""
    harness, bound_react, _ = _build_tool()
    result = asyncio.run(bound_react(message_id="-75060854", emoji_id="76"))

    assert result["success"] is True
    assert harness.query_service.calls[0]["message_id"] == "-75060854"


def test_emoji_search_tool_returns_candidates():
    _, _, bound_search = _build_tool()
    result = asyncio.run(bound_search(keyword="无语", limit=3))

    assert result["success"] is True
    assert len(result["candidates"]) <= 3
    assert "无语" in result["keyword"]


def test_emoji_search_tool_clamps_limit():
    _, _, bound_search = _build_tool()
    result = asyncio.run(bound_search(keyword="开心", limit=999))
    assert len(result["candidates"]) <= 10


def test_emoji_search_tool_empty_keyword():
    _, _, bound_search = _build_tool()
    result = asyncio.run(bound_search(keyword="  "))
    assert result["success"] is False
