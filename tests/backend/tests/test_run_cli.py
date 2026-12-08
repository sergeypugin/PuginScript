"""Юнит-тесты общей точки входа: трансляция и запуск одной командой.

Без --input программа без команды in не должна касаться stdin: в pytest
чтение stdin падает, так что эти тесты -- регрессия на жадное чтение.
"""

from pathlib import Path

import pytest

from src.cli import main

_ROOT = Path(__file__).resolve().parents[3]


def test_run_translates_and_executes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(_ROOT / "examples" / "hello.ps")]) == 0
    captured = capsys.readouterr()
    assert captured.out == "Hello, World!\n"
    # успешный прогон печатает только вывод программы: дамп модели -- на авариях
    assert captured.err == ""


def test_run_without_pipeline_flag_forwarded(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(_ROOT / "examples" / "hello.ps"), "--no-pipeline"]) == 0
    assert capsys.readouterr().out == "Hello, World!\n"


def test_program_with_include_needs_no_stdin(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(_ROOT / "examples" / "constants_demo.ps")]) == 0
    assert "86400" in capsys.readouterr().out


def test_compile_error_stops_before_run(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(_ROOT / "examples" / "equality.ps")]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "сравнение массивов" in captured.err
