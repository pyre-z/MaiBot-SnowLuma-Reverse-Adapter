"""出站消息段编码器。"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional

import json
import logging
import re

from ...data.faces import QQ_FACE_DESCRIPTIONS
from .pangu import apply_pangu_spacing
from .text_style import strip_trailing_chat_punctuation

SYNTHETIC_MESSAGE_ID_PREFIX = "qq-"

# 同名表情优先使用映射表中的首个 ID，避免 Unicode 别名覆盖 QQ 原生表情。
QQ_FACE_IDS_BY_NAME: Dict[str, str] = {}
for _face_id, _face_name in QQ_FACE_DESCRIPTIONS.items():
    if _face_id.isdecimal():
        QQ_FACE_IDS_BY_NAME.setdefault(_face_name, _face_id)
QQ_TEXT_FACE_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_/:])/("
    + "|".join(re.escape(name) for name in sorted(QQ_FACE_IDS_BY_NAME, key=len, reverse=True))
    + r")(?!\w)"
)

# 出站小表情 token：``[小表情#187]``。入站锚点 ``[小表情·幽灵#187]`` 带名字，
# 由下面的 QQ_FACE_ANCHOR_PATTERN 单独处理。
QQ_FACE_TOKEN_PATTERN = re.compile(r"\[小表情#([^\]\n]{1,16})\]")

# 出站锚点兜底：``[小表情·幽灵#187]``。入站渲染用这个带名字的写法，模型引用
# 别人刚发的表情时会把锚点原样抄回来——不认它就等于模型想发表情却只发出一串
# 内部字符串。只在 ``#ID`` 通过表情表校验时才转，避免把乱码当成表情发出去。
# 名字段允许带 emoticon-vision 追加的视觉描述（``·幽灵：白色小幽灵|发呆``），
# 因此只要求出现 ``#数字`` 结尾，不校验名字与 ID 是否匹配。
QQ_FACE_ANCHOR_PATTERN = re.compile(r"\[小表情·[^\[\]\n]{1,60}#(\d{1,6})\]")

# 出站表情名兜底：模型常把 QQ 内置表情写成 ``[汗]``、``[吃瓜]`` 这类旧式中文写法，
# 而 token 约定只认 ``[小表情#ID]``。这里只匹配表情表里真实存在的名字（最长优先），
# 命中才转表情，``[图片]``、``[注]`` 这类普通方括号文本保持原文。
QQ_FACE_NAME_TOKEN_PATTERN = re.compile(
    r"\[(" + "|".join(re.escape(name) for name in sorted(QQ_FACE_IDS_BY_NAME, key=len, reverse=True)) + r")\]"
)

# 无法使用的出站小表情标记：裸 ``[小表情]``（模型漏写 ID）、
# ``[小表情#表外ID]``、``[小表情·名字#表外ID]``。这些一律静默剥掉而不是保留原文：
# 露出的内部标记在群里就是乱码，比少一个表情难看得多（replyer 提示词自己也这么要求）。
# 只看形状不看表内容，所以与三个转换开关无关——开关关掉时也不该把标记发给对方。
QQ_FACE_MARKER_PATTERN = re.compile(
    r"\[小表情(?:·[^\[\]\n]{1,60})?(?:#[^\]\n]{0,16})?\]"
)


class QQOutboundSegmentEncoder:
    """将 Host 消息段转换为 OneBot 消息段。"""

    def __init__(
        self,
        enable_text_face_conversion: Optional[Callable[[], bool]] = None,
        enable_text_face_token: Optional[Callable[[], bool]] = None,
        enable_text_face_name_token: Optional[Callable[[], bool]] = None,
        enable_pangu_spacing: Optional[Callable[[], bool]] = None,
        enable_pangu_spacing_digits: Optional[Callable[[], bool]] = None,
        enable_trailing_punctuation_strip: Optional[Callable[[], bool]] = None,
    ) -> None:
        """初始化出站消息段编码器。

        Args:
            enable_text_face_conversion: 返回「``/表情名`` 文本转表情」开关的回调。
            enable_text_face_token: 返回「``[小表情#ID]`` token 转表情」开关的回调。
            enable_text_face_name_token: 返回「``[汗]`` 这类表情名兜底」开关的回调。
            enable_pangu_spacing: 返回「盘古之白」开关的回调。
            enable_pangu_spacing_digits: 返回「数字也参与盘古之白」开关的回调；未接线时默认开启。
            enable_trailing_punctuation_strip: 返回「删掉结尾句号/冒号」开关的回调。
        """
        self._logger = logging.getLogger(__name__)
        self._enable_text_face_conversion = enable_text_face_conversion
        self._enable_text_face_token = enable_text_face_token
        self._enable_text_face_name_token = enable_text_face_name_token
        self._enable_pangu_spacing = enable_pangu_spacing
        self._enable_pangu_spacing_digits = enable_pangu_spacing_digits
        self._enable_trailing_punctuation_strip = enable_trailing_punctuation_strip
        self._segment_builders: Dict[str, Callable[[Mapping[str, Any]], List[Dict[str, Any]]]] = {
            "at": self._build_at_segments,
            "dict": self._build_dict_segments,
            "emoji": self._build_emoji_segments,
            "face": self._build_face_segments,
            "file": self._build_file_segments,
            "forward": self._build_forward_segments,
            "image": self._build_image_segments,
            "imageurl": self._build_imageurl_segments,
            "json": self._build_json_segments,
            "music": self._build_music_segments,
            "reply": self._build_reply_segments,
            "text": self._build_text_segments,
            "video": self._build_video_segments,
            "videourl": self._build_videourl_segments,
            "voice": self._build_voice_segments,
            "voiceurl": self._build_voiceurl_segments,
        }

    def convert_segments(self, raw_message: Any) -> List[Dict[str, Any]]:
        """将 Host 消息段转换为 OneBot 消息段。

        Args:
            raw_message: Host 侧 ``raw_message`` 字段。

        Returns:
            List[Dict[str, Any]]: OneBot 消息段列表。
        """
        if not isinstance(raw_message, list):
            return [{"type": "text", "data": {"text": ""}}]

        outbound_segments: List[Dict[str, Any]] = []
        for item in raw_message:
            if not isinstance(item, Mapping):
                continue

            item_type = str(item.get("type") or "").strip()
            if item_type in {"mface", "poke", "inline_keyboard"}:
                self._logger_debug(f"{item_type} 无 MaiBot 等价结构，降级为文本")
                outbound_segments.append({"type": "text", "data": {"text": f"[{item_type}]"}})
                continue
            segment_builder = self._segment_builders.get(item_type)
            if segment_builder is None:
                fallback_text = f"[unsupported:{item_type or 'unknown'}]"
                outbound_segments.append({"type": "text", "data": {"text": fallback_text}})
                continue

            built_segments = segment_builder(item)
            if built_segments:
                outbound_segments.extend(built_segments)
                continue

            # 无法定位的引用只需移除，不应把控制段转换成聊天正文。
            if item_type == "reply":
                continue

            fallback_text = self._build_empty_segment_fallback(item_type)
            outbound_segments.append({"type": "text", "data": {"text": fallback_text}})

        if not outbound_segments:
            outbound_segments.append({"type": "text", "data": {"text": ""}})
        if self._flag_enabled(self._enable_trailing_punctuation_strip):
            self._strip_trailing_chat_punctuation(outbound_segments)
        return outbound_segments

    @staticmethod
    def _strip_trailing_chat_punctuation(segments: List[Dict[str, Any]]) -> None:
        """删除最后一段文本结尾的 ``。`` / ``：``。"""

        for segment in reversed(segments):
            if segment.get("type") != "text":
                continue
            data = segment.get("data")
            if not isinstance(data, dict):
                return
            original = str(data.get("text") or "")
            data["text"] = strip_trailing_chat_punctuation(original)
            return

    def _logger_debug(self, message: str) -> None:
        """Emit a debug explanation when a host-only segment is flattened."""
        self._logger.debug(message)

    @staticmethod
    def _build_empty_segment_fallback(item_type: str) -> str:
        """为缺少有效数据的消息段生成占位文本。

        Args:
            item_type: 原始消息段类型。

        Returns:
            str: 用于降级展示的占位文本。
        """
        normalized_type = item_type or "unknown"
        fallback_map = {
            "emoji": "[emoji]",
            "face": "[face]",
            "file": "[file]",
            "image": "[image]",
            "imageurl": "[image]",
            "music": "[music]",
            "video": "[video]",
            "videourl": "[video]",
            "voice": "[voice]",
            "voiceurl": "[voice]",
        }
        return fallback_map.get(normalized_type, f"[unsupported:{normalized_type}]")

    def _build_text_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造文本消息段。

        支持三种文本内联小表情写法，各自独立开关：

        * ``/幽灵`` → 按中文名查表（``enable_text_face_conversion``）
        * ``[小表情#187]`` → 按 ID 直转（``enable_text_face_token``），工具专用写法
        * ``[汗]`` → 按中文名兜底（``enable_text_face_name_token``），兼容模型旧式写法

        未收录的数字 ID、非数字 ID 与表情表里没有的方括号文本一律保留原文，避免把普通文本吃掉。

        Args:
            item: Host 侧文本消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 消息段列表。
        """
        text_value = str(item.get("data") or "")
        if self._flag_enabled(self._enable_pangu_spacing):
            text_value = apply_pangu_spacing(
                text_value,
                spacing_digits=self._digit_spacing_enabled(),
            )
        matches = self._collect_face_matches(text_value)
        # 先算出「哪些标记真能转」，再把剩下的（裸 tag、表外 ID、无 ID 的视觉描述锚点）
        # 整段剥掉；否则它们会作为内部标记原样出现在对方聊天窗口里。
        # 剥离会改变下标，所以剥完必须重新收集一次。
        text_value = self._strip_unused_face_markers(
            text_value, {(start, end) for start, end, _ in matches}
        )
        matches = self._collect_face_matches(text_value)

        if not matches:
            return [{"type": "text", "data": {"text": text_value}}]

        matches.sort(key=lambda entry: entry[0])
        segments: List[Dict[str, Any]] = []
        cursor = 0
        for start, end, face_id in matches:
            if start < cursor:
                continue
            if start > cursor:
                segments.append({"type": "text", "data": {"text": text_value[cursor:start]}})
            segments.append({"type": "face", "data": {"id": face_id}})
            cursor = end
        if cursor < len(text_value):
            segments.append({"type": "text", "data": {"text": text_value[cursor:]}})
        # 剥掉标记后可能只剩空白或空串，此时退回单个空文本段，保持可发送结构。
        if not segments:
            segments.append({"type": "text", "data": {"text": ""}})
        return segments

    def _collect_face_matches(self, text_value: str) -> List[tuple[int, int, str]]:
        """收集当前文本里能真正转成 QQ 原生表情的片段。

        Args:
            text_value: 盘古之白处理后的正文。

        Returns:
            List[tuple[int, int, str]]: ``(起, 止, face_id)``；未排序。
        """
        matches: List[tuple[int, int, str]] = []
        if self._flag_enabled(self._enable_text_face_conversion):
            matches.extend(
                (match.start(), match.end(), QQ_FACE_IDS_BY_NAME[match.group(1)])
                for match in QQ_TEXT_FACE_PATTERN.finditer(text_value)
            )
        if self._flag_enabled(self._enable_text_face_token):
            for match in QQ_FACE_TOKEN_PATTERN.finditer(text_value):
                face_id = match.group(1).strip()
                if not face_id.isdecimal() or face_id not in QQ_FACE_DESCRIPTIONS:
                    continue
                matches.append((match.start(), match.end(), face_id))
            # 入站锚点 ``[小表情·幽灵#187]`` 是模型最容易抄错的写法：它就在上下文里，
            # 比工具教的 ``[小表情#187]`` 更顺手。这里同样要求 ID 在表情表内才转。
            for match in QQ_FACE_ANCHOR_PATTERN.finditer(text_value):
                face_id = match.group(1).strip()
                if face_id not in QQ_FACE_DESCRIPTIONS:
                    continue
                matches.append((match.start(), match.end(), face_id))
        if self._flag_enabled(self._enable_text_face_name_token):
            matches.extend(
                (match.start(), match.end(), QQ_FACE_IDS_BY_NAME[match.group(1)])
                for match in QQ_FACE_NAME_TOKEN_PATTERN.finditer(text_value)
            )
        return matches

    @staticmethod
    def _strip_unused_face_markers(text_value: str, converted_spans: set[tuple[int, int]]) -> str:
        """删除不会转成表情的 ``[小表情…]`` 标记。

        模型漏写 ID（裸 ``[小表情]``）、填了表情表里没有的 ID（``[小表情#184]``）、
        或整段抄回带视觉描述却没有 ID 的锚点，都属于发出去只会暴露内部格式的情况。
        这里连同标记前后多余的空格一起清掉，避免留下「自己 [小表情]」这种空洞。

        Args:
            text_value: 待处理正文。
            converted_spans: 会被转换成表情的片段区间集合，这些必须原样保留。

        Returns:
            str: 去掉无效标记后的正文。
        """
        if "小表情" not in text_value:
            return text_value
        removed = 0

        def substitute(match: "re.Match[str]") -> str:
            nonlocal removed
            if (match.start(), match.end()) in converted_spans:
                return match.group(0)
            removed += 1
            return ""

        stripped = QQ_FACE_MARKER_PATTERN.sub(substitute, text_value)
        if not removed:
            return stripped
        # 标记去掉后收拾空格：标点前的空格、连续空格、段尾空格。
        stripped = re.sub(r"[ \t]+(?=[，。！？、；：）】」!?,.;:])", "", stripped)
        stripped = re.sub(r"[ \t]{2,}", " ", stripped)
        return stripped.rstrip(" \t")

    @staticmethod
    def _flag_enabled(flag: Optional[Callable[[], bool]]) -> bool:
        """判断开关回调是否允许当前转换。"""

        return flag is not None and bool(flag())

    def _digit_spacing_enabled(self) -> bool:
        """判断数字是否参与盘古之白；未接线时按开启处理。"""

        if self._enable_pangu_spacing_digits is None:
            return True
        return bool(self._enable_pangu_spacing_digits())

    def _build_at_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造 @ 消息段。

        Args:
            item: Host 侧 @ 消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot @ 消息段列表。
        """
        item_data = item.get("data")
        if not isinstance(item_data, Mapping):
            return []
        target_user_id = str(item_data.get("target_user_id") or "").strip()
        if not target_user_id:
            return []
        return [{"type": "at", "data": {"qq": target_user_id}}]

    def _build_reply_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造回复消息段。

        适配器合成的内部消息 ID（``qq-`` 前缀）与空引用（0）无法在平台侧定位，
        统一丢弃引用、保留正文。

        Args:
            item: Host 侧回复消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 回复消息段列表。
        """
        item_data = item.get("data")
        if isinstance(item_data, Mapping):
            target_message_id = str(item_data.get("target_message_id") or "").strip()
        else:
            target_message_id = str(item_data or "").strip()
        target_message_id = self._normalize_outbound_reply_id(target_message_id)
        if not target_message_id:
            return []
        return [{"type": "reply", "data": {"id": target_message_id}}]

    @staticmethod
    def _normalize_outbound_reply_id(value: str) -> str:
        """规范化出站引用消息 ID。

        Args:
            value: Host 侧 ``target_message_id``。

        Returns:
            str: 可用于平台引用的消息 ID；无效时返回空字符串。
        """

        normalized_value = str(value or "").strip()
        if not normalized_value:
            return ""
        if normalized_value.startswith(f"{SYNTHETIC_MESSAGE_ID_PREFIX}"):
            return ""
        try:
            reply_id = int(normalized_value)
        except ValueError:
            return normalized_value
        if reply_id == 0:
            return ""
        return str(reply_id)

    def _build_image_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造图片消息段。

        Args:
            item: Host 侧图片消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 图片消息段列表。
        """
        binary_base64 = str(item.get("binary_data_base64") or "").strip()
        if not binary_base64:
            return []
        return [{"type": "image", "data": {"file": f"base64://{binary_base64}", "sub_type": 0}}]

    def _build_emoji_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造动画表情消息段。

        Args:
            item: Host 侧表情消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 表情消息段列表。
        """
        binary_base64 = str(item.get("binary_data_base64") or "").strip()
        if not binary_base64:
            return []
        return [
            {
                "type": "image",
                "data": {
                    "file": f"base64://{binary_base64}",
                    "sub_type": 1,
                    "summary": "[动画表情]",
                },
            }
        ]

    def _build_voice_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造语音消息段。

        Args:
            item: Host 侧语音消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 语音消息段列表。
        """
        return [self._build_voice_segment(item)]

    def _build_voiceurl_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造基于 URL 的语音消息段。

        Args:
            item: Host 侧语音 URL 消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 语音消息段列表。
        """
        voice_url_segment = self._build_url_media_segment("record", item.get("data"))
        return [voice_url_segment] if voice_url_segment else []

    def _build_face_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造 QQ 原生表情消息段。

        Args:
            item: Host 侧表情消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 表情消息段列表。
        """
        face_segment = self._build_face_segment(item.get("data"))
        return [face_segment] if face_segment else []

    def _build_imageurl_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造基于 URL 的图片消息段。

        Args:
            item: Host 侧图片 URL 消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 图片消息段列表。
        """
        image_segment = self._build_url_media_segment("image", item.get("data"))
        return [image_segment] if image_segment else []

    def _build_videourl_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造基于 URL 的视频消息段。

        Args:
            item: Host 侧视频 URL 消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 视频消息段列表。
        """
        video_segment = self._build_url_media_segment("video", item.get("data"))
        return [video_segment] if video_segment else []

    def _build_video_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造视频消息段。

        Args:
            item: Host 侧视频消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 视频消息段列表。
        """
        video_segment = self._build_video_segment(item)
        return [video_segment] if video_segment else []

    def _build_file_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造文件消息段。

        Args:
            item: Host 侧文件消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 文件消息段列表。
        """
        file_segment = self._build_file_segment(item.get("data"))
        return [file_segment] if file_segment else []

    def _build_music_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造音乐卡片消息段。

        Args:
            item: Host 侧音乐消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 音乐消息段列表。
        """
        music_segment = self._build_music_segment(item.get("data"))
        return [music_segment] if music_segment else []

    def _build_forward_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造合并转发消息段。

        Args:
            item: Host 侧转发消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 转发节点列表。
        """
        item_data = item.get("data")
        if not isinstance(item_data, list):
            return []
        return self._build_forward_nodes(item_data)

    def _build_dict_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造 ``DictComponent`` 消息段。

        Args:
            item: Host 侧 ``DictComponent`` 消息段。

        Returns:
            List[Dict[str, Any]]: 构造后的 OneBot 消息段列表。
        """
        item_data = item.get("data")
        if not isinstance(item_data, Mapping):
            return []
        dict_segment = self._build_dict_component_segment(item_data)
        return [dict_segment] if dict_segment else []

    def _build_voice_segment(self, item: Mapping[str, Any]) -> Dict[str, Any]:
        """构造语音消息段。

        Args:
            item: Host 侧语音消息段。

        Returns:
            Dict[str, Any]: OneBot ``record`` 消息段；缺少有效数据时返回占位文本段。
        """
        binary_base64 = str(item.get("binary_data_base64") or "").strip()
        if binary_base64:
            return {"type": "record", "data": {"file": f"base64://{binary_base64}"}}

        item_data = item.get("data")
        if url_media_segment := self._build_url_media_segment("record", item_data):
            return url_media_segment
        return {"type": "text", "data": {"text": "[voice]"}}

    def _build_face_segment(self, item_data: Any) -> Dict[str, Any]:
        """构造 QQ 原生表情消息段。

        Args:
            item_data: Host 侧表情段数据。

        Returns:
            Dict[str, Any]: OneBot ``face`` 段；缺少有效表情 ID 时返回空字典。
        """
        face_id = ""
        if isinstance(item_data, Mapping):
            face_id = str(item_data.get("id") or "").strip()
        else:
            face_id = str(item_data or "").strip()
        if not face_id:
            return {}
        return {"type": "face", "data": {"id": face_id}}

    def _build_video_segment(self, item: Mapping[str, Any]) -> Dict[str, Any]:
        """构造视频消息段。

        Args:
            item: Host 侧视频消息段。

        Returns:
            Dict[str, Any]: OneBot ``video`` 消息段；缺少有效数据时返回空字典。
        """
        binary_base64 = str(item.get("binary_data_base64") or "").strip()
        if binary_base64:
            return {"type": "video", "data": {"file": f"base64://{binary_base64}"}}
        return self._build_url_media_segment("video", item.get("data"))

    def _build_file_segment(self, item_data: Any) -> Dict[str, Any]:
        """构造文件消息段。

        Args:
            item_data: Host 侧文件段数据。

        Returns:
            Dict[str, Any]: OneBot ``file`` 段；缺少有效数据时返回空字典。
        """
        if isinstance(item_data, str):
            normalized_file = item_data.strip()
            if not normalized_file:
                return {}
            return {"type": "file", "data": {"file": self._normalize_file_reference(normalized_file)}}

        if not isinstance(item_data, Mapping):
            return {}

        raw_file = str(item_data.get("file") or "").strip()
        raw_path = str(item_data.get("path") or "").strip()
        raw_url = str(item_data.get("url") or "").strip()
        file_ref = raw_file or raw_path or raw_url
        if not file_ref:
            return {}

        data: Dict[str, Any] = {"file": self._normalize_file_reference(file_ref)}
        for optional_field in ("name", "thumb"):
            optional_value = str(item_data.get(optional_field) or "").strip()
            if optional_value:
                data[optional_field] = optional_value
        return {"type": "file", "data": data}

    def _build_music_segment(self, item_data: Any) -> Dict[str, Any]:
        """构造音乐卡片消息段。

        Args:
            item_data: Host 侧音乐段数据。

        Returns:
            Dict[str, Any]: OneBot ``music`` 段；缺少有效数据时返回空字典。
        """
        if isinstance(item_data, str):
            normalized_song_id = item_data.strip()
            if not normalized_song_id:
                return {}
            return {"type": "music", "data": {"type": "163", "id": normalized_song_id}}

        if not isinstance(item_data, Mapping):
            return {}

        platform = str(item_data.get("type") or "163").strip() or "163"
        if platform not in {"163", "qq"}:
            platform = "163"
        song_id = str(item_data.get("id") or "").strip()
        if not song_id:
            return {}
        return {"type": "music", "data": {"type": platform, "id": song_id}}

    def _build_url_media_segment(self, segment_type: str, item_data: Any) -> Dict[str, Any]:
        """构造基于 URL 或文件引用的媒体消息段。

        Args:
            segment_type: 目标消息段类型。
            item_data: Host 侧消息段数据。

        Returns:
            Dict[str, Any]: NapCat 媒体消息段；缺少有效引用时返回空字典。
        """
        if isinstance(item_data, Mapping):
            file_reference = str(item_data.get("file") or item_data.get("url") or "").strip()
        else:
            file_reference = str(item_data or "").strip()
        if not file_reference:
            return {}
        return {"type": segment_type, "data": {"file": self._normalize_file_reference(file_reference)}}

    @staticmethod
    def _normalize_file_reference(file_reference: str) -> str:
        """规范化文件引用字符串。

        Args:
            file_reference: 原始文件引用。

        Returns:
            str: 可供 对端使用的文件引用。
        """
        if file_reference.startswith(("base64://", "file://", "http://", "https://")):
            return file_reference
        return f"file://{file_reference}"

    def _build_forward_nodes(self, forward_nodes: List[Any]) -> List[Dict[str, Any]]:
        """构造 OneBot 转发节点列表。

        Args:
            forward_nodes: 内部转发节点列表。

        Returns:
            List[Dict[str, Any]]: OneBot 转发节点列表。
        """
        built_nodes: List[Dict[str, Any]] = []
        for node in forward_nodes:
            if not isinstance(node, Mapping):
                continue
            raw_content = node.get("content", [])
            node_segments = self.convert_segments(raw_content)
            built_nodes.append(
                {
                    "type": "node",
                    "data": {
                        "name": str(node.get("user_nickname") or node.get("user_cardname") or "QQ用户"),
                        "uin": str(node.get("user_id") or ""),
                        "content": node_segments,
                    },
                }
            )
        return built_nodes

    def _build_json_segments(self, item: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """构造顶层 ``json`` 消息段（插件直接发送 OneBot 风格段时使用）。

        Args:
            item: Host 侧消息段，``data`` 可能是 ``{"data": <卡片>}`` 或直接是卡片。

        Returns:
            List[Dict[str, Any]]: OneBot ``json`` 消息段列表。
        """
        item_data = item.get("data")
        # 兼容 {"data": {"data": "...card..."}} 与 {"data": "<card>"} 两种写法
        if isinstance(item_data, Mapping) and "data" in item_data:
            raw_payload: Any = item_data.get("data")
        else:
            raw_payload = item_data
        return [self._build_json_card_segment(raw_payload)]

    def _build_json_card_segment(self, raw_payload: Any) -> Dict[str, Any]:
        """构造 QQ 小程序 / JSON 卡片消息段。

        Host 的 ``ctx.send.custom("json", ...)`` 会包装成
        ``DictComponent(data={"type": "json", "data": <卡片>})``，其中卡片可能是
        已序列化的 JSON 字符串，也可能是 dict。OneBot 的 ``json`` 段要求
        ``data.data`` 是 JSON 字符串，因此这里统一归一化成字符串。

        无效卡片（空值、解析失败、非对象、缺少 ``app``/``meta``）直接抛
        ``ValueError``，避免像以前那样发出 ``[unsupported:json]`` 占位文本
        却回报发送成功。

        Args:
            raw_payload: ``DictComponent`` 内 ``type=json`` 的载荷。

        Returns:
            Dict[str, Any]: ``{"type": "json", "data": {"data": <json_str>}}``。

        Raises:
            ValueError: 卡片内容缺失或不是合法的卡片对象。
        """
        if raw_payload is None:
            raise ValueError("json 卡片内容为空")

        if isinstance(raw_payload, str):
            card_text = raw_payload.strip()
        elif isinstance(raw_payload, Mapping):
            card_text = json.dumps(dict(raw_payload), ensure_ascii=False)
        else:
            raise ValueError(f"json 卡片内容必须是对象或 JSON 字符串，收到 {type(raw_payload).__name__}")

        if not card_text:
            raise ValueError("json 卡片内容为空")

        try:
            card_object = json.loads(card_text)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"json 卡片不是合法 JSON: {exc}") from exc

        if not isinstance(card_object, dict):
            raise ValueError("json 卡片必须是 JSON 对象，不能是数组或标量")
        if not card_object:
            raise ValueError("json 卡片内容为空对象")
        # QQ 卡片至少要有 app 与 meta，缺失时协议端会拒收，提前报错便于排查。
        if "app" not in card_object or "meta" not in card_object:
            raise ValueError(
                "json 卡片缺少必要字段 app/meta，不是 QQ 小程序卡片格式"
            )

        return {"type": "json", "data": {"data": card_text}}

    def _build_dict_component_segment(self, item_data: Mapping[str, Any]) -> Dict[str, Any]:
        """尽力将 ``DictComponent`` 转换为 OneBot 消息段。

        Args:
            item_data: ``DictComponent`` 原始数据。

        Returns:
            Dict[str, Any]: OneBot 消息段；不支持时返回占位文本段。
        """
        raw_type = str(item_data.get("type") or "").strip()
        raw_payload = item_data.get("data", item_data)
        if raw_type == "file":
            return self._build_file_segment(raw_payload)
        if raw_type == "json":
            return self._build_json_card_segment(raw_payload)
        if raw_type == "music":
            return self._build_music_segment(raw_payload)
        if raw_type == "video":
            if isinstance(raw_payload, Mapping):
                pseudo_item: Dict[str, Any] = {
                    "binary_data_base64": raw_payload.get("binary_data_base64"),
                    "data": raw_payload,
                }
                return self._build_video_segment(pseudo_item)
            return self._build_video_segment({"data": raw_payload})
        if raw_type == "face":
            return self._build_face_segment(raw_payload)
        if raw_type == "voiceurl":
            return self._build_url_media_segment("record", raw_payload)
        if raw_type == "imageurl":
            return self._build_url_media_segment("image", raw_payload)
        if raw_type == "videourl":
            return self._build_url_media_segment("video", raw_payload)
        if raw_type in {"image", "record", "reply", "at"} and isinstance(raw_payload, Mapping):
            return {"type": raw_type, "data": dict(raw_payload)}
        return {"type": "text", "data": {"text": f"[unsupported:{raw_type or 'dict'}]"}}
