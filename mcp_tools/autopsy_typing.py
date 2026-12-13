from enum import StrEnum
from pathlib import Path
from typing import Any


class MCPStatus(StrEnum):
    """
    Autopsy MCP 원본 증거 조회 결과 상태 코드를 정의합니다.

    Note:
        명세서 8쪽 `query_evidence()` 반환 계약의 `status` 필드에 대응합니다.
    """

    VERIFIED = "verified"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"


type StrPath = str | Path
type JSONValue = None | bool | int | float | str | list[JSONValue] | dict[str, JSONValue]
type JSONDict = dict[str, JSONValue]


def plain_dict_factory(items: list[tuple[str, Any]]) -> dict[str, Any]:
    """
    dataclass `asdict()` 직렬화 시 StrEnum 값을 순수 `str`로 변환합니다.

    Args:
        items: `asdict()`가 전달하는 `(필드명, 값)` `tuple`의 `list`.

    Returns:
        StrEnum이 순수 `str`로 치환된 `dict`.
    """
    return {k: (str(v) if isinstance(v, StrEnum) else v) for k, v in items}


__all__ = [
    "MCPStatus",
    "StrPath",
    "JSONValue",
    "JSONDict",
    "plain_dict_factory",
]
