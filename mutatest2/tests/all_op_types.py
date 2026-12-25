"""All op types for integration testing."""

# flake8: noqa

from typing import Any


def binop_types() -> None:
    x: float = 100 + 1 - 80 / 10 * 2
    y: int = 5**6
    z: int = 10 % 3 // 4


def binop_bit_cmp_types() -> None:
    x: int = 256 & 1
    y: int = 256 | 2
    z: int = 256 ^ 3


def binop_bit_shift_types() -> None:
    x: int = 256 >> 1
    y: int = 256 << 1


def compare_types(a: int, b: int) -> None:
    x: bool = a == b
    x = a != b
    x = a >= b
    x = a <= b
    x = a < b
    x = a > b


def compare_is_types(a: object) -> None:
    x: bool = a is None
    y: bool = a is not None


def compare_in_types(a: Any) -> None:
    x: bool = a in [1, 2, 3]
    y: bool = a not in "zyx"


def boolop_types(a: bool, b: bool) -> None:
    x: bool = a and b
    y: bool = a or b


def named_constant_types(a: Any) -> None:
    a = True
    a = False
    a = None


def aug_assign_types(a: float, b: float) -> None:
    a += b
    a -= b
    a *= b
    a /= b


def index_types(a: list[int]) -> None:
    x: int = a[1]
    y: int = a[-1]
    z: int = a[0]


def if_types(a: object) -> None:
    if a:
        x: object = a


def slice_types(a: list[int]) -> None:
    x: list[int] = a[:10]
    y: list[int] = a[10:]
    z: list[int] = a[::2]  # will be skipped
