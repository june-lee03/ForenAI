from enum import StrEnum
from pathlib import Path
from typing import Any


type StrPath = str | Path
type StrEnumInput[E: StrEnum] = E | str

type JSONValue = None | bool | int | float | str | list[JSONValue] | dict[str, JSONValue]
type JSONDict = dict[str, JSONValue]

type DiskSlot = tuple[str, int, int]
type CommandSpec = tuple[str, list[str]]


def plain_dict_factory(items: list[tuple[str, Any]]) -> dict[str, Any]:
    """
    dataclass `asdict()` 직렬화 시 StrEnum 값을 순수 `str`로 변환합니다.

    Args:
        items: `asdict()`가 전달하는 `(필드명, 값)` `tuple`의 `list`.

    Returns:
        JSON 직렬화에 안전한 순수 파이썬 `dict`.
    """
    return {k: (str(v) if isinstance(v, StrEnum) else v) for k, v in items}


__all__ = [
    "StrPath",
    "StrEnumInput",
    "JSONValue",
    "JSONDict",
    "DiskSlot",
    "CommandSpec",
    "plain_dict_factory",
]
