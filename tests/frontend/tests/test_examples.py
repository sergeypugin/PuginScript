from pathlib import Path

from src.translator.parser import parse
from src.translator.semantic import check
from tests.generate_goldens import error_line

_ROOT = Path(__file__).resolve().parents[3]
_EXAMPLES = _ROOT / "examples"
_AST_GOLDEN = _ROOT / "tests" / "frontend" / "ast_goldens"


def test_examples() -> None:
    for path in sorted(_EXAMPLES.glob("*.ps")):
        result = check(parse(str(path)))
        golden = _AST_GOLDEN / f"{path.stem}.errors"
        if golden.exists():
            expected = golden.read_text(encoding="utf-8")
            assert [error_line(error) for error in result.errors] == (
                expected.splitlines()
            ), path.name
        else:
            assert result.errors == [], path.name
