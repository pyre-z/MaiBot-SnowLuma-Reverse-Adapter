"""QQ JSON / 小程序卡片出站编码测试（对齐上游 issue #26）。"""

from __future__ import annotations

import json

import pytest

from snowluma_reverse.protocol.outbound.segment_encoder import QQOutboundSegmentEncoder

CARD = {
    "app": "com.tencent.miniapp_01",
    "meta": {"detail_1": {"title": "B 站视频", "desc": "分享一个视频"}},
}
CARD_TEXT = json.dumps(CARD, ensure_ascii=False)


def _encode(raw_message):
    return QQOutboundSegmentEncoder().convert_segments(raw_message)


def test_sdk_custom_wrapped_card_becomes_json_segment():
    """ctx.send.custom("json", ...) 产生的 DictComponent 应编成 json 段。"""
    segments = _encode([{"type": "dict", "data": {"type": "json", "data": CARD_TEXT}}])
    assert segments == [{"type": "json", "data": {"data": CARD_TEXT}}]


def test_dict_payload_is_serialized_to_json_string():
    """卡片以 dict 传入时序列化成字符串，中文不转义。"""
    segments = _encode([{"type": "dict", "data": {"type": "json", "data": CARD}}])
    assert len(segments) == 1
    segment = segments[0]
    assert segment["type"] == "json"
    payload = json.loads(segment["data"]["data"])
    assert payload == CARD
    # ensure_ascii=False，中文保持可读
    assert "B 站视频" in segment["data"]["data"]


def test_toplevel_json_segment_supported():
    """插件直接发 {"type": "json"} 也能编码。"""
    segments = _encode([{"type": "json", "data": {"data": CARD_TEXT}}])
    assert segments == [{"type": "json", "data": {"data": CARD_TEXT}}]


def test_toplevel_json_with_bare_card_payload():
    segments = _encode([{"type": "json", "data": CARD_TEXT}])
    assert segments == [{"type": "json", "data": {"data": CARD_TEXT}}]


def test_card_fields_preserved_verbatim():
    """签名等字段必须原样保留，不能被重排或丢弃。"""
    signed = dict(CARD)
    signed["extra"] = {"sign": "abc123+/=", "nested": {"k": [1, 2, 3]}}
    segments = _encode([{"type": "json", "data": {"data": signed}}])
    restored = json.loads(segments[0]["data"]["data"])
    assert restored["extra"]["sign"] == "abc123+/="
    assert restored["extra"]["nested"]["k"] == [1, 2, 3]


@pytest.mark.parametrize(
    "bad_payload",
    [
        None,
        "",
        "   ",
        "not a json",
        "[]",
        "[1,2,3]",
        '"just a string"',
        "123",
        "{}",
        '{"app": "x"}',
        '{"meta": {}}',
    ],
)
def test_invalid_card_raises_instead_of_placeholder(bad_payload):
    """无效卡片必须报错，不能像以前那样发 [unsupported:json] 却回报成功。"""
    with pytest.raises(ValueError):
        _encode([{"type": "dict", "data": {"type": "json", "data": bad_payload}}])


def test_no_unsupported_placeholder_for_json():
    """回归：json 段不能再降级成占位文本。"""
    segments = _encode([{"type": "dict", "data": {"type": "json", "data": CARD}}])
    rendered = json.dumps(segments, ensure_ascii=False)
    assert "unsupported" not in rendered


def test_card_mixed_with_text_keeps_order():
    """卡片与文本混发时顺序保持不变（先生成卡片再发感想）。"""
    segments = _encode(
        [
            {"type": "dict", "data": {"type": "json", "data": CARD}},
            {"type": "text", "data": "这个视频不错"},
        ]
    )
    assert segments[0]["type"] == "json"
    assert segments[1]["type"] == "text"
