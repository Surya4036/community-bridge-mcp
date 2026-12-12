"""T1: money helpers (NFR-1)."""

import ast
import pathlib

import pytest

from community_bridge.money import MAX_AMOUNT_CENTS, format_cents, is_valid_amount


@pytest.mark.parametrize(
    ("cents", "display"),
    [(0, "$0.00"), (1, "$0.01"), (30_000, "$300.00"), (970_000, "$9,700.00"), (100_000_000, "$1,000,000.00")],
)
def test_format_cents(cents: int, display: str) -> None:
    assert format_cents(cents) == display


def test_format_cents_rejects_float() -> None:
    with pytest.raises(TypeError):
        format_cents(300.0)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [1, 30_000, MAX_AMOUNT_CENTS])
def test_valid_amounts(value: int) -> None:
    assert is_valid_amount(value)


@pytest.mark.parametrize("value", [0, -5, MAX_AMOUNT_CENTS + 1, 300.0, "300", True, None])
def test_invalid_amounts(value: object) -> None:
    assert not is_valid_amount(value)


def test_no_float_in_source() -> None:
    """NFR-1: no `float` name and no float literal anywhere in the package (docstrings excluded)."""
    src = pathlib.Path(__file__).resolve().parents[1] / "src" / "community_bridge"
    offenders = []
    for path in src.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Name) and node.id == "float":
                offenders.append(f"{path.name}:{node.lineno} float")
            if isinstance(node, ast.Constant) and type(node.value) is float:
                offenders.append(f"{path.name}:{node.lineno} {node.value!r}")
    assert offenders == []
