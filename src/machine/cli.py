"""Консольный интерфейс модели процессора: образ .bin на входе, прогон, дамп."""

import argparse
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from src.isa import OPCODE, OPCODE_SHIFT, REGISTER_COUNT, SP_REGISTER, unpack_bin
from src.machine.config import RAM_SIZE
from src.machine.console import ConsoleSink, console_input
from src.machine.machine import Machine, StopKind
from src.machine.pipeline import PipelineMachine

_TICK_LIMIT_REACHED = 124  # пауза по --max-ticks
_USAGE_ERROR = 2  # неверные флаги
_INTERRUPTED = 130  # Ctrl+C во время ввода или прогона (128 + SIGINT)
_PC_OUT_OF_PROGRAM = 255  # верх байта: вне диапазона trap-кодов
_EXIT_CODE_MASK = 0xFF  # код процесса -- байт, поэтому R4 и trap-код надо усекать

_JOURNAL_ROW = "{pc:>6} - {ticks:>4} - {mnemonic}{ops}{chg}"


def _build_machine(data: bytes, tokens: Iterable[int], pipeline: bool) -> Machine | PipelineMachine:
    cls: type[Machine] | type[PipelineMachine] = PipelineMachine if pipeline else Machine
    return cls.from_bin(data, tokens)


def _run_to_stop(machine: Machine | PipelineMachine, max_ticks: int | None) -> bool:
    """Прогон до останова или лимита тактов; True -- останов по лимиту."""
    if max_ticks is None:
        machine.run()
        return False
    for _ in range(max_ticks):
        if machine.stopped:
            return False
        if isinstance(machine, PipelineMachine):
            machine.step()
        else:
            machine.micro_step()
    return not machine.stopped


def _reads_input(code: Sequence[int]) -> bool:
    """Истинно, если среди слов кода есть команда in: иначе stdin не трогаем.

    Память команд неизменяема (гарвардская архитектура), поэтому статичный
    просмотр опкодов точен: команда in вне кода появиться не может.
    """
    return any(word >> OPCODE_SHIFT == OPCODE["in"] for word in code)


def _write_journal(machine: Machine | PipelineMachine, path: Path) -> None:
    mode = (
        "# режим: конвейер; такты -- стадии EX"
        if isinstance(machine, PipelineMachine)
        else "# режим: без конвейера; такты -- полный цикл с fetch"
    )
    # старт RF: нули, SP -- вершина RAM; дальше -- дельты между строками
    registers = [0] * REGISTER_COUNT
    registers[SP_REGISTER] = RAM_SIZE
    lines = [mode]
    for entry in machine.journal:
        changed = [
            f"R{i}={entry.registers[i]}"
            for i in range(REGISTER_COUNT)
            if entry.registers[i] != registers[i]
        ]
        registers = list(entry.registers)
        lines.append(_JOURNAL_ROW.format(
            pc=entry.pc,
            ticks=entry.ticks,
            mnemonic=entry.mnemonic,
            ops=((" - " + "; ".join(entry.ops)) if entry.ops else ""),
            chg=((" - " + "; ".join(changed)) if changed else ""),
        ))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    """Прогон с чистой обработкой Ctrl+C: без обёртки KeyboardInterrupt даёт трейсбек."""
    try:
        return _main(argv)
    except KeyboardInterrupt:
        print("прервано пользователем (Ctrl+C)", file=sys.stderr)
        return _INTERRUPTED


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.machine",
        description="Модель процессора PuginScript: образ .bin -> прогон, вывод, дамп",
    )
    parser.add_argument("image", type=Path, help="загружаемый образ .bin")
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
        help=(
            "остановить после N тактов и вывести дамп: без конвейера такт -- "
            "это fetch или строка микропрограммы, с конвейером -- такт конвейера"
        ),
    )
    parser.add_argument("--journal", type=Path, help="файл журнала работы")
    options = parser.parse_args(argv)

    if options.max_ticks is not None and options.max_ticks < 0:
        print("--max-ticks: ожидалось неотрицательное число", file=sys.stderr)
        return _USAGE_ERROR

    try:
        data = options.image.read_bytes()
    except OSError as error:
        print(f"не удалось прочитать вход: {error}", file=sys.stderr)
        return _USAGE_ERROR
    try:
        _, code = unpack_bin(data)
    except ValueError as error:  # битый .bin: разбор образа или граница статики
        print(f"не удалось загрузить образ: {error}", file=sys.stderr)
        return _USAGE_ERROR
    interactive_input = options.input is None and sys.stdin.isatty()
    # sink только при консольном выводе: при перенаправленном stdout байты
    # должны писаться в исходном виде, без текстового перекодирования
    sink = ConsoleSink() if interactive_input and sys.stdout.isatty() else None
    try:
        if options.input is not None:
            tokens: Iterable[int] = options.input.read_bytes()
        elif _reads_input(code):
            if interactive_input:
                tokens = console_input()
            else:
                tokens = sys.stdin.buffer.read()
        else:
            # в коде нет команды in: программе ввод недоступен, stdin не читаем
            tokens = b""
    except OSError as error:
        print(f"не удалось прочитать вход: {error}", file=sys.stderr)
        return _USAGE_ERROR

    try:
        machine = _build_machine(data, tokens, pipeline=not options.no_pipeline)
    except ValueError as error:  # битый .bin: разбор образа или граница статики
        print(f"не удалось загрузить образ: {error}", file=sys.stderr)
        return _USAGE_ERROR
    if sink is not None:  # sink назначается после конструирования: PMIO доступен напрямую
        machine.dp.pmio.output_sink = sink.write

    try:
        paused = _run_to_stop(machine, options.max_ticks)
    except OSError as error:  # ленивый stdin читается во время прогона
        print(f"не удалось прочитать вход: {error}", file=sys.stderr)
        return _USAGE_ERROR

    if sink is None:  # в интерактивном режиме вывод уже напечатан по мере out
        sys.stdout.buffer.write(machine.output)
        sys.stdout.buffer.flush()
    else:
        sink.flush()

    if options.journal is not None:
        try:
            _write_journal(machine, options.journal)
        except OSError as error:
            print(f"не удалось записать журнал: {error}", file=sys.stderr)
            return _USAGE_ERROR

    # чистый останов (halt, исчерпание входа) не печатает ничего: stdout уже содержит
    # вывод программы, код выхода -- итог; полный дамп -- только на аварийный останов
    clean = machine.stop_kind in (StopKind.HALT, StopKind.INPUT_EXHAUSTED) and not paused
    if not clean:
        print(machine.dump(paused=paused), file=sys.stderr)

    if paused:
        return _TICK_LIMIT_REACHED
    if machine.stop_kind is StopKind.TRAP:
        return (machine.trap_code or 0) & _EXIT_CODE_MASK
    if machine.stop_kind is StopKind.PC_OUT_OF_PROGRAM:
        return _PC_OUT_OF_PROGRAM
    if machine.stop_kind is StopKind.INPUT_EXHAUSTED:
        return 0
    return machine.exit_code & _EXIT_CODE_MASK  # halt: код программы из R4
