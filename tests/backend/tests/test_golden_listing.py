"""Golden-тесты трансляции: листинги обязательных примеров."""

from pathlib import Path

import pytest

from src.translator.codegen import codegen, listing
from src.translator.parser import parse
from src.translator.semantic import check

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[2]
_EXAMPLES = _ROOT / "examples"
_MACHINE_GOLDEN = _HERE.parent / "machine_goldens"
# Берём только примеры, для которых уже есть listing-golden
_GOLDEN_EXAMPLES = sorted(
    path for path in _EXAMPLES.glob("*.ps")
    if (_MACHINE_GOLDEN / path.stem / f"{path.stem}.lst").is_file()
)

@pytest.mark.parametrize("path", _GOLDEN_EXAMPLES, ids=[path.stem for path in _GOLDEN_EXAMPLES])
def test_listing_matches_golden(path: Path) -> None:
    golden_path = _MACHINE_GOLDEN / path.stem / f"{path.stem}.lst"
    expected = golden_path.read_text(encoding="utf-8")
    assert expected.endswith("\n"), f"{golden_path} must end with a newline"

    program = parse(str(path))
    result = check(program)
    assert not result.errors, path.name
    assert listing(codegen(program, result)) + "\n" == expected, path.name
