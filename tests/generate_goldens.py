"""Пересборка golden-эталонов: AST, ошибки семантики и машинные прогоны.

Запуск вручную с корня проекта:
python tests/generate_goldens.py          # все эталоны
python tests/generate_goldens.py ast      # только AST и ошибки семантики
python tests/generate_goldens.py machine  # только машинные прогоны

Наборы:
- tests/frontend/ast_goldens/<name>.sexp -- S-выражение AST примера
- tests/frontend/ast_goldens/<name>.errors -- ошибки семантики, по строке на ошибку
- tests/backend/machine_goldens/<name>/ -- папка на программу:
    - <name>.ps (+ включаемые .h)
    - <name>.bin
    - <name>.lst
    - <name>.toml -- шапка прогона: config, input, output, results
    - <name>.journal.toml -- журнал, одна команда в одной строке
- tests/backend/machine_goldens/summary.md -- сводная таблица тактов
"""

import sys
from pathlib import Path
from typing import cast

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import tomllib  # noqa: E402

from src.translator.codegen import codegen, listing  # noqa: E402
from src.translator.errors import TranslatorError  # noqa: E402
from src.translator.lexer import TokenKind, lex  # noqa: E402
from src.translator.parser import parse  # noqa: E402
from src.translator.semantic import check  # noqa: E402

_EXAMPLES = _ROOT / "examples"
_AST_GOLDEN = _ROOT / "tests" / "frontend" / "ast_goldens"
_MACHINE_GOLDEN = _ROOT / "tests" / "backend" / "machine_goldens"

_MODES: dict[str, tuple[str, ...]] = {
    "ast": ("ast",),
    "machine": ("machine",),
    "all": ("ast", "machine"),
}


def _examples() -> list[Path]:
    return sorted(_EXAMPLES.glob("*.ps"))


def _include_names(text: str, path: Path) -> list[str]:
    """Пути из директив include; лексер тот же, что у парсера."""
    tokens = lex(text, str(path))
    return [
        following.value
        for token, following in zip(tokens, tokens[1:], strict=False)
        if token.kind is TokenKind.INCLUDE and isinstance(following.value, str)
    ]


def _collect_includes(path: Path) -> list[str]:
    """Имена .h, включаемых исходником (включая вложенные)."""
    found: list[str] = []
    seen: set[Path] = set()

    def walk(file: Path) -> None:
        if file in seen:
            return
        seen.add(file)
        for raw in _include_names(file.read_text(encoding="utf-8"), file):
            if raw == "stdlib.h":
                continue
            if Path(raw).name != raw:  # golden-папка плоская: include без подпапок
                raise AssertionError(f"include {raw!r} в {file.name}: ожидается плоский путь")
            found.append(raw)
            walk(file.parent / raw)

    walk(path)
    return found


# Ввод каждой программы: sort -- count и числа; power_many -- count и пары
# base/exp; double_precision -- hi/lo обоих чисел; cat останавливается
# по исчерпанию входа
_INPUTS: dict[str, bytes] = {
    "cat": b"Hi\n",
    "hello_user_name": b"Alice\n",
    "sort": b"3\n3\n1\n2\n",
    "power_many": b"2\n2\n10\n3\n4\n",
    "glob_match": b"a*c\nabbbc\n",
    "double_precision": b"1\n2147483647\n0\n1\n",
}


def _toml_char(char: str) -> str:
    """Символ в TOML-литерале: базовые экранирования и управляющие как \\uXXXX."""
    basic = {
        "\\": "\\\\",
        '"': '\\"',
        "\n": "\\n",
        "\r": "\\r",
        "\t": "\\t",
        "\b": "\\b",
        "\f": "\\f",
    }
    if char in basic:
        return basic[char]
    if ord(char) < 0x20 or ord(char) == 0x7F:
        return f"\\u{ord(char):04x}"
    return char


def _toml_value(value: object) -> str:
    """Скаляр, список скаляров или маленькая inline-таблица."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return '"' + "".join(_toml_char(char) for char in value) + '"'
    if isinstance(value, list):
        items = cast("list[object]", value)
        return "[" + ", ".join(_toml_value(item) for item in items) + "]"
    if isinstance(value, dict):
        table = cast("dict[str, object]", value)
        pairs = [f"{key} = {_toml_value(item)}" for key, item in table.items()]
        return "{ " + ", ".join(pairs) + " }" if pairs else "{}"
    raise TypeError(f"нет сериализации для {type(value).__name__}")


def _write_toml(path: Path, sections: dict[str, dict[str, object]]) -> None:
    """Шапка прогона; опциональные поля (trap_code без trap) не пишутся."""
    lines: list[str] = []
    for name, table in sections.items():
        lines.append(f"[{name}]")
        for key, value in table.items():
            if value is not None:
                lines.append(f"{key} = {_toml_value(value)}")
        lines.append("")
    path.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8", newline="\n")


# Журнал в эталоне хранится фрагментом: голова (старт прогона) и хвост
# (останов) -- самые информативные части; середина вырезается, полный
# журнал пересобирает generate_goldens.py
_JOURNAL_KEEP_ALL = 700
_JOURNAL_HEAD = 500
_JOURNAL_TAIL = 200


def journal_excerpt(
    rows: list[dict[str, object]],
) -> tuple[list[dict[str, object]], list[dict[str, object]], int]:
    """Голова и хвост эталона и число вырезанных строк (0 -- уместился целиком)."""
    if len(rows) <= _JOURNAL_KEEP_ALL:
        return rows, [], 0
    return (
        rows[:_JOURNAL_HEAD],
        rows[len(rows) - _JOURNAL_TAIL:],
        len(rows) - _JOURNAL_HEAD - _JOURNAL_TAIL,
    )


def _write_journal(path: Path, journal: list[dict[str, object]]) -> None:
    """Одна команда -- одна строка; крупные прогоны хранятся фрагментом:
    голова прогона, маркер на месте выреза, хвост прогона."""
    head, tail, skipped = journal_excerpt(journal)
    if skipped:
        lines = [
            "journal = [",
            *(f"  {_toml_value(row)}," for row in head),
            f"  # ... вырезано {skipped} строк, полный журнал пересобирает generate_goldens.py ...",
            *(f"  {_toml_value(row)}," for row in tail),
            "]",
        ]
    elif head:
        lines = ["journal = [", *(f"  {_toml_value(row)}," for row in head), "]"]
    else:
        lines = ["journal = []"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _write_summary(stats: list[tuple[str, int, int]]) -> None:
    """Сводная таблица тактов по всем программам: база против конвейера."""
    if not stats:
        return
    total_base = sum(base for _, base, _ in stats)
    total_pipeline = sum(pipeline for _, _, pipeline in stats)
    lines = [
        "# Машинные прогоны: такты",
        "",
        "| программа | такты (база) | такты (конвейер) | ускорение |",
        "|---|---:|---:|---:|",
        *(
            f"| {name} | {base} | {pipeline} | {base / pipeline:.2f} |"
            for name, base, pipeline in stats
        ),
        f"| **итого** | {total_base} | {total_pipeline} | {total_base / total_pipeline:.2f} |",
        "",
    ]
    (_MACHINE_GOLDEN / "summary.md").write_text(
        "\n".join(lines), encoding="utf-8", newline="\n"
    )


def _journal_delta(prev: tuple[int, ...], now: tuple[int, ...]) -> dict[str, int]:
    return {f"R{i}": now[i] for i in range(len(now)) if prev[i] != now[i]}


def _initial_registers(ram_size: int) -> tuple[int, ...]:
    from src.isa import REGISTER_COUNT, SP_REGISTER

    registers = [0] * REGISTER_COUNT
    registers[SP_REGISTER] = ram_size
    return tuple(registers)


def error_line(error: TranslatorError) -> str:
    """Строка golden-файла: путь относительно examples, позиция, текст."""
    file = Path(error.location.file)
    try:
        where = file.relative_to(_EXAMPLES)
    except ValueError:
        where = file
    return f"{where.as_posix()}:{error.location.line}:{error.location.column}: {error.message}"


def _write_ast(paths: list[Path]) -> None:
    from src.translator.syntax_tree import dump

    _AST_GOLDEN.mkdir(parents=True, exist_ok=True)
    live: set[str] = set()
    for path in paths:
        program = parse(str(path))
        result = check(program)
        sexp = _AST_GOLDEN / f"{path.stem}.sexp"
        sexp.write_text(dump(program) + "\n", encoding="utf-8", newline="\n")
        live.add(sexp.name)
        errors = [error_line(error) for error in result.errors]
        if errors:
            target = _AST_GOLDEN / f"{path.stem}.errors"
            target.write_text(
                "".join(line + "\n" for line in errors), encoding="utf-8", newline="\n"
            )
            live.add(target.name)
            print("errors  ", path.stem, f"({len(errors)})")
        else:
            print("ast     ", path.stem)
    for stale in sorted(_AST_GOLDEN.iterdir()):
        assert stale.name in live, (
            f"ast_goldens: устаревший файл {stale.name} -- удалите вручную"
        )


def _write_machine(paths: list[Path]) -> None:
    from src.machine.config import RAM_SIZE
    from src.machine.machine import Machine
    from src.machine.pipeline import PipelineMachine

    stats: list[tuple[str, int, int]] = []
    for path in paths:
        program = parse(str(path))
        result = check(program)
        if result.errors:
            print("skip    ", path.stem, "-- ошибки семантики, golden-ы ведут ast-режим")
            continue
        translation = codegen(program, result)

        folder = _MACHINE_GOLDEN / path.stem
        folder.mkdir(parents=True, exist_ok=True)
        includes = _collect_includes(path)
        (folder / path.name).write_text(
            path.read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
        )
        for include in includes:
            (folder / include).write_text(
                (path.parent / include).read_text(encoding="utf-8"),
                encoding="utf-8",
                newline="\n",
            )
        (folder / f"{path.stem}.bin").write_bytes(translation.binary)
        (folder / f"{path.stem}.lst").write_text(
            listing(translation) + "\n", encoding="utf-8", newline="\n"
        )
        allowed = {
            path.name, f"{path.stem}.bin", f"{path.stem}.lst", f"{path.stem}.toml",
            f"{path.stem}.journal.toml", *includes,
        }

        input_data = _INPUTS.get(path.stem, b"")
        base = Machine.from_bin(translation.binary, input_data)
        base.run()
        pipeline = PipelineMachine.from_bin(translation.binary, input_data)
        pipeline.run()

        registers = _initial_registers(RAM_SIZE)
        journal_rows: list[dict[str, object]] = []
        for entry in base.journal:
            changed = _journal_delta(registers, entry.registers)
            registers = entry.registers
            journal_rows.append({
                "pc": entry.pc,
                "ticks": entry.ticks,
                "mnemonic": entry.mnemonic,
                "src": translation.source_map[entry.pc] or "gen",
                "ops": list(entry.ops),
                "chg": changed,
            })

        _write_toml(
            folder / f"{path.stem}.toml",
            sections={
                "config": {"mode": "base"},
                "input": {"data": input_data.decode("utf-8")},
                "output": {"data": bytes(base.dp.pmio.output).decode("utf-8")},
                "results": {
                    "stop": base.stop_kind.value if base.stop_kind else "",
                    "trap_code": base.trap_code,
                    "exit_code": base.exit_code,
                    "ticks": base.ticks,
                    "ticks_pipeline": pipeline.ticks,
                },
            },
        )
        _write_journal(folder / f"{path.stem}.journal.toml", journal_rows)
        actual = {entry.name for entry in folder.iterdir()}
        assert actual == allowed, (
            f"machine_goldens/{path.stem}: лишние файлы {sorted(actual - allowed)}"
        )
        stats.append((path.stem, base.ticks, pipeline.ticks))
        print("machine ", path.stem, f"({len(journal_rows)} строк журнала)")

    _write_summary(stats)

    # состав golden-папок должен совпадать с примерами; расхождение --
    # ручная чистка, генератор ничего не удаляет
    live = {path.stem for path in paths} | {"summary.md"}
    if _MACHINE_GOLDEN.is_dir():
        for stale in sorted(_MACHINE_GOLDEN.iterdir()):
            assert stale.name in live, (
                f"machine_goldens: устаревший эталон {stale.name} -- удалите вручную"
            )


def verify() -> None:
    """Самопроверка: каждый сгенерированный TOML обязан парситься обратно."""
    for path in sorted(_MACHINE_GOLDEN.glob("*/*.toml")):
        with path.open("rb") as file:
            tomllib.load(file)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode not in _MODES:
        sys.exit(f"режимы: {', '.join(_MODES)} (по умолчанию all)")
    paths = _examples()
    if "ast" in _MODES[mode]:
        _write_ast(paths)
    if "machine" in _MODES[mode]:
        _write_machine(paths)
        verify()


if __name__ == "__main__":
    main()
