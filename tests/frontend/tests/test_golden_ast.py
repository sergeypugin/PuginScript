"""Golden-тесты AST примеров."""

from pathlib import Path

import pytest

from src.translator.parser import parse
from src.translator.syntax_tree import dump

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[2]
_EXAMPLES = _ROOT / "examples"
_AST_GOLDEN = _HERE.parent / "ast_goldens"
_GOLDEN_PATHS = sorted(_AST_GOLDEN.glob("*.sexp"))


@pytest.mark.parametrize("golden_path", _GOLDEN_PATHS, ids=[path.stem for path in _GOLDEN_PATHS])
def test_ast_matches_golden(golden_path: Path) -> None:
    source = _EXAMPLES / f"{golden_path.stem}.ps"
    expected = golden_path.read_text(encoding="utf-8")
    assert source.is_file(), f"missing source for {golden_path}"
    assert expected.endswith("\n"), f"{golden_path} must end with a newline"
    assert dump(parse(str(source))) + "\n" == expected, source.name
