"""Юнит-проверки сериализатора TOML в генераторе golden-ов (сам скрипт эталоны не использует)."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from src.isa import REGISTER_COUNT, SP_REGISTER

_SPEC = importlib.util.spec_from_file_location(
    "generate_goldens", Path(__file__).resolve().parent / "generate_goldens.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_gg: ModuleType = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_gg)


def test_toml_value_escapes_specials() -> None:
    assert _gg._toml_value('a"b\\c') == '"a\\"b\\\\c"'
    assert _gg._toml_value("n\rt\bf\x01x") == '"n\\rt\\bf\\u0001x"'
    assert _gg._toml_value("del\x7f") == '"del\\u007f"'
    assert _gg._toml_value("plain") == '"plain"'


def test_toml_value_scalars() -> None:
    assert _gg._toml_value(True) == "true"
    assert _gg._toml_value(False) == "false"
    assert _gg._toml_value(7) == "7"
    assert _gg._toml_value([]) == "[]"
    assert _gg._toml_value({"R1": 2}) == "{ R1 = 2 }"


def test_collect_includes_finds_nested() -> None:
    # constants_demo: include в первой строке; вложенных include в примерах нет,
    # но обход рекурсивен и сходит с ума только на повторных файлах
    root = Path(__file__).resolve().parents[1]
    assert _gg._collect_includes(root / "examples" / "constants_demo.ps") == ["constants.h"]
    assert _gg._collect_includes(root / "examples" / "hello.ps") == []
    assert _gg._collect_includes(root / "examples" / "array_stdlib.ps") == []


def test_collect_includes_walks_nested(tmp_path: Path) -> None:
    (tmp_path / "lib.h").write_text('include "base.h";\n', encoding="utf-8")
    (tmp_path / "base.h").write_text("const int N = 4;\n", encoding="utf-8")
    source = tmp_path / "main.ps"
    source.write_text('include "lib.h";\n', encoding="utf-8")

    assert _gg._collect_includes(source) == ["lib.h", "base.h"]


def test_collect_includes_rejects_subfolder(tmp_path: Path) -> None:
    source = tmp_path / "main.ps"
    source.write_text('include "sub/lib.h";\n', encoding="utf-8")

    with pytest.raises(AssertionError):
        _gg._collect_includes(source)


def test_journal_delta_lists_changed_registers() -> None:
    assert _gg._journal_delta((0, 0, 0), (0, 5, 0)) == {"R1": 5}
    assert _gg._journal_delta((1, 2, 3), (1, 2, 3)) == {}
    assert _gg._journal_delta((0, 0, 0), (9, 8, 7)) == {"R0": 9, "R1": 8, "R2": 7}


def test_initial_registers_zero_with_sp() -> None:
    registers = _gg._initial_registers(4096)

    assert len(registers) == REGISTER_COUNT
    assert all(value == 0 for i, value in enumerate(registers) if i != SP_REGISTER)
    assert registers[SP_REGISTER] == 4096


def test_write_toml_skips_none_fields(tmp_path: Path) -> None:
    target = tmp_path / "sample.toml"
    _gg._write_toml(target, {"results": {"stop": "halt", "trap_code": None, "ticks": 5}})

    assert target.read_text(encoding="utf-8").splitlines() == [
        "[results]",
        'stop = "halt"',
        "ticks = 5",
    ]


def test_journal_excerpt_keeps_small_whole() -> None:
    rows = [{"pc": index} for index in range(700)]
    head, tail, skipped = _gg.journal_excerpt(rows)

    assert head == rows
    assert tail == []
    assert skipped == 0


def test_journal_excerpt_cuts_middle() -> None:
    rows = [{"pc": index} for index in range(1000)]
    head, tail, skipped = _gg.journal_excerpt(rows)

    assert [row["pc"] for row in head] == list(range(500))
    assert [row["pc"] for row in tail] == list(range(800, 1000))
    assert skipped == 300


def test_write_journal_one_line_per_command(tmp_path: Path) -> None:
    target = tmp_path / "sample.toml"
    _gg._write_journal(target, [{"pc": 0, "mnemonic": "li R1, 7", "chg": {"R1": 7}}])

    assert target.read_text(encoding="utf-8").splitlines() == [
        "journal = [",
        '  { pc = 0, mnemonic = "li R1, 7", chg = { R1 = 7 } },',
        "]",
    ]


def test_write_journal_empty(tmp_path: Path) -> None:
    target = tmp_path / "sample.toml"
    _gg._write_journal(target, [])

    assert target.read_text(encoding="utf-8") == "journal = []\n"
