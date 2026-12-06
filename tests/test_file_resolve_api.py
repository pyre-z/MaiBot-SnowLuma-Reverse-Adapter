"""Host 附件回源 API（adapter.files.resolve）行为测试。"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

from snowluma_reverse.apis.file import QQFileApiMixin


class FakeQueryService:
    def __init__(self, data: Any = None, error: Exception | None = None) -> None:
        self.calls: List[tuple[str, Dict[str, Any]]] = []
        self._data = data
        self._error = error

    async def call_action_data(self, action: str, params: Dict[str, Any]) -> Any:
        self.calls.append((action, dict(params)))
        if self._error is not None:
            raise self._error
        return self._data


def make_service(data: Any = None, error: Exception | None = None) -> QQFileApiMixin:
    class Service(QQFileApiMixin):
        def _ensure_runtime_components(self) -> None:
            return None

    service = Service()
    service._query_service = FakeQueryService(data=data, error=error)
    return service


@pytest.mark.asyncio
async def test_resolve_group_file_uses_group_url_action():
    service = make_service(data={"url": "https://cdn.invalid/f"})
    result = await service.api_resolve_file(
        {"group_id": "756889380", "user_id": "2187732207", "file_id": "/abc", "busid": 102}
    )

    assert result == {"url": "https://cdn.invalid/f"}
    action, params = service._query_service.calls[0]
    assert action == "get_group_file_url"
    assert params == {"group_id": 756889380, "file_id": "/abc", "busid": 102}


@pytest.mark.asyncio
async def test_resolve_group_file_omits_default_busid():
    """busid 缺省 0 不能下发：对端会把合法非负整数当真，忽略规范默认值。"""
    service = make_service(data={"url": "https://cdn.invalid/f"})
    await service.api_resolve_file({"group_id": "756889380", "user_id": "1", "file_id": "/abc", "busid": 0})

    _, params = service._query_service.calls[0]
    assert "busid" not in params


@pytest.mark.asyncio
async def test_resolve_private_file_uses_private_url_action_with_hash():
    service = make_service(data={"url": "https://cdn.invalid/p"})
    result = await service.api_resolve_file({"user_id": "1453868428648775844", "file_id": "/xyz", "file_hash": "md5x"})

    assert result == {"url": "https://cdn.invalid/p"}
    action, params = service._query_service.calls[0]
    assert action == "get_private_file_url"
    assert params == {"file_id": "/xyz", "user_id": 1453868428648775844, "file_hash": "md5x"}


@pytest.mark.asyncio
async def test_resolve_requires_file_id():
    service = make_service(data={"url": "https://cdn.invalid/f"})
    with pytest.raises(ValueError):
        await service.api_resolve_file({"group_id": "1"})

    with pytest.raises(ValueError):
        await service.api_resolve_file("not-a-dict")


@pytest.mark.asyncio
async def test_resolve_fails_when_peer_returns_no_url():
    """拿不到直链必须失败，不能返回空串让宿主下载空文件。"""
    service = make_service(data={})
    with pytest.raises(RuntimeError):
        await service.api_resolve_file({"group_id": "1", "file_id": "/abc"})
