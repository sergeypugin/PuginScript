"""Общая точка входа цепочки: трансляция и запуск программы одной командой.

ТЗ определяет транслятор и модель как отдельные консольные приложения;
этот вход -- обёртка над ними для быстрого прогона: бинарник собирается
во временном каталоге и сразу подаётся модели. Вывод модели в stderr
(дамп, подсказка про stdin) показывается только при аварийном коде
выхода: успешный прогон печатает ровно вывод программы.
"""

import argparse
import contextlib
import io
import sys
import tempfile
from pathlib import Path

from src.machine import cli as machine_cli
from src.translator import cli as translator_cli


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="puginscript",
        description="Трансляция и запуск PuginScript одной командой",
    )
    parser.add_argument("source", type=Path, help="программа .ps")
    parser.add_argument(
        "--input",
        type=Path,
        help="файл входного потока (по умолчанию -- stdin)",
    )
    parser.add_argument(
        "--no-pipeline",
        action="store_true",
        help="машина без конвейера (сравнение числа тактов)",
    )
    parser.add_argument(
        "--max-ticks",
        type=int,
        metavar="N",
        help="остановить после N тактов и вывести дамп",
    )
    parser.add_argument("--journal", type=Path, help="файл журнала работы")
    options = parser.parse_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        code = translator_cli.main([str(options.source), "-o", tmp])
        if code != 0:
            return code
        machine_args = [str(Path(tmp) / f"{options.source.stem}.bin")]
        if options.input is not None:
            machine_args += ["--input", str(options.input)]
        if options.no_pipeline:
            machine_args.append("--no-pipeline")
        if options.max_ticks is not None:
            machine_args += ["--max-ticks", str(options.max_ticks)]
        if options.journal is not None:
            machine_args += ["--journal", str(options.journal)]
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = machine_cli.main(machine_args)
        if code != 0:
            sys.stderr.write(stderr.getvalue())
        return code


if __name__ == "__main__":
    main()
