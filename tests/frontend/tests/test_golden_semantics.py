"""Golden-тесты семантики примеров."""

from pathlib import Path

from src.translator.parser import parse
from src.translator.semantic import check
from tests.generate_goldens import error_line

_ROOT = Path(__file__).resolve().parents[3]
_EXAMPLES = _ROOT / "examples"
_AST_GOLDEN = _ROOT / "tests" / "frontend" / "ast_goldens"
_GOLDEN_PATHS = sorted(_AST_GOLDEN.glob("*.sexp"))


def test_example_semantics_match_goldens() -> None:
    for golden_path in _GOLDEN_PATHS:
        path = _EXAMPLES / f"{golden_path.stem}.ps"
        assert path.is_file(), f"missing source for {golden_path}"
        result = check(parse(str(path)))
        golden = _AST_GOLDEN / f"{path.stem}.errors"
        if golden.exists():
            expected = golden.read_text(encoding="utf-8")
            assert [error_line(error) for error in result.errors] == (
                expected.splitlines()
            ), path.name
        else:
            assert result.errors == [], path.name
