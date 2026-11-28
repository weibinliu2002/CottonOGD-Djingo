"""v1 API 测试断言助手：统一信封 {code, message, data}。"""
from __future__ import annotations


def assert_ok(resp, *, http_status: int = 200, message: str | None = None):
    """断言成功信封，返回 data 部分。"""
    assert resp.status_code == http_status, (
        f'expected HTTP {http_status}, got {resp.status_code}: '
        f'{resp.content[:500]!r}')
    payload = resp.json()
    assert payload.get('code') == 0, payload
    if message is not None:
        assert payload.get('message') == message, payload
    assert 'data' in payload, payload
    return payload['data']


def assert_error(resp, *, code: int, http_status: int | None = None,
                 message_contains: str | None = None):
    """断言错误信封，返回完整 payload。"""
    expected_http = http_status if http_status is not None else code // 100
    assert resp.status_code == expected_http, (
        f'expected HTTP {expected_http}, got {resp.status_code}: '
        f'{resp.content[:500]!r}')
    payload = resp.json()
    assert payload.get('code') == code, payload
    assert payload.get('message'), payload
    if message_contains is not None:
        assert message_contains in payload['message'], payload
    return payload