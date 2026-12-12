"""Тесты консольного интерфейса модели: запуск .bin, ввод, лимит тактов, журнал."""

import io
import subprocess
import sys
import unittest.mock
from pathlib import Path

import pytest

from src.isa import (
    RESULT_REGISTER,
    TRAP_DIV_ZERO,
    Halt,
    I,
    In,
    Instruction,
    Out,
    R,
    S,
    Trap,
    pack_bin,
)
from src.machine import cli as machine_cli
from src.machine.cli import main
from src.machine.machine import Machine, StopKind

_ROOT = Path(__file__).resolve().parents[3]


def _image(*code: Instruction, static: bytes = b"") -> bytes:
    return pack_bin(static, list(code))


def _run(
    image: Path,
    *args: str,
    input_bytes: bytes = b"",
) -> int:
    """main() с подменённым stdin: чтение входа по умолчанию идёт из него."""
    with unittest.mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(input_bytes))):
        return main([str(image), *args])


def test_out_program_prints_input_byte(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # in R4; out R4, 1; halt: код процесса из R4 -- выведенный байт
    image = tmp_path / "echo.bin"
    image.write_bytes(_image(
        In(rd=4, port=0),
        Out(rs=4, port=1),
        Halt(),
    ))
    input_file = tmp_path / "in.txt"
    input_file.write_bytes(b"Z")

    assert _run(image, "--input", str(input_file)) == ord("Z")
    assert capsys.readouterr().out == "Z"


def test_trap_exit_code(tmp_path: Path) -> None:
    image = tmp_path / "trap.bin"
    image.write_bytes(_image(Trap(code=9)))

    assert _run(image) == 9


def test_trap_exit_code_matches_isa_constant(tmp_path: Path) -> None:
    # системная trap от кодогена: код процесса -- trap-код из isa.py, не магическое число
    image = tmp_path / "divzero.bin"
    image.write_bytes(_image(
        I(mnemonic="addi", rd=2, rs1=0, imm=0),
        R(mnemonic="div", rd=1, rs1=2, rs2=2),
    ))

    assert _run(image) == TRAP_DIV_ZERO


def test_pc_out_of_program_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # программа без halt: после последней команды PC уходит за границу
    image = tmp_path / "nohalt.bin"
    image.write_bytes(_image(R("add", 1, 2, 3)))

    assert _run(image) == 255
    assert "PC вне программы" in capsys.readouterr().err


def test_journal_write_error_exit_code(tmp_path: Path) -> None:
    image = tmp_path / "halt.bin"
    image.write_bytes(_image(Halt()))

    missing_dir = tmp_path / "no_such_dir"
    assert _run(image, "--journal", str(missing_dir / "j.txt")) == 2


def test_input_exhausted_exit_code(tmp_path: Path) -> None:
    image = tmp_path / "in.bin"
    image.write_bytes(_image(In(rd=4, port=0), Halt()))

    assert _run(image) == 0


def test_halt_exit_code_is_r4_both_machines(tmp_path: Path) -> None:
    # код halt из R4, у обеих машин, и совпадает с состоянием прямого прогона
    image = tmp_path / "ret.bin"
    image.write_bytes(_image(
        I(mnemonic="addi", rd=RESULT_REGISTER, rs1=0, imm=7),
        Halt(),
    ))

    direct = Machine.from_bin(image.read_bytes())
    direct.run()
    assert direct.stop_kind is StopKind.HALT
    assert direct.exit_code == direct.dp.registers.read(RESULT_REGISTER)

    assert _run(image) == direct.exit_code
    assert _run(image, "--no-pipeline") == direct.exit_code


def test_halt_exit_code_truncated_to_byte(tmp_path: Path) -> None:
    # R4 = 0x102: код процесса -- младший байт (контракт exit code ОС)
    image = tmp_path / "wide.bin"
    image.write_bytes(_image(
        I(mnemonic="lui", rd=RESULT_REGISTER, rs1=0, imm=1),
        I(mnemonic="ori", rd=RESULT_REGISTER, rs1=RESULT_REGISTER, imm=2),
        Halt(),
    ))

    assert _run(image) == 2


def test_max_ticks_pauses_exit_code(tmp_path: Path) -> None:
    image = tmp_path / "in.bin"
    image.write_bytes(_image(In(rd=4, port=0), Halt()))

    assert _run(image, "--max-ticks", "1") == 124


def test_max_ticks_zero_runs_nothing(tmp_path: Path) -> None:
    image = tmp_path / "trap.bin"
    image.write_bytes(_image(Trap(code=9)))

    assert _run(image, "--max-ticks", "0") == 124


def test_negative_max_ticks_is_usage_error(tmp_path: Path) -> None:
    image = tmp_path / "in.bin"
    image.write_bytes(_image(Halt()))

    assert _run(image, "--max-ticks", "-1") == 2


def test_malformed_image_is_usage_error(tmp_path: Path) -> None:
    image = tmp_path / "bad.bin"
    image.write_bytes(b"\x03\x00\x00\x00\x00")  # static_size не кратен 4

    assert _run(image) == 2


def test_truncated_image_is_usage_error(tmp_path: Path) -> None:
    image = tmp_path / "cut.bin"
    image.write_bytes(b"\x08\x00\x00\x00\x00\x00")  # статики заявлено больше, чем есть

    assert _run(image) == 2


def test_static_too_big_is_usage_error(tmp_path: Path) -> None:
    from src.machine.config import RAM_SIZE

    image = tmp_path / "big.bin"
    image.write_bytes(b"\x04\x00\x10\x00" + b"\x00" * RAM_SIZE)  # static_size больше RAM

    assert _run(image) == 2


def test_missing_image_is_usage_error(tmp_path: Path) -> None:
    assert main([str(tmp_path / "nope.bin")]) == 2


def test_journal_file(tmp_path: Path) -> None:
    image = tmp_path / "add.bin"
    # R4 = R4 + R5, halt: 2 команды по 2 такта без конвейера
    image.write_bytes(_image(
        R(mnemonic="add", rd=4, rs1=4, rs2=5),
        Halt(),
    ))
    journal = tmp_path / "journal.txt"

    assert _run(image, "--no-pipeline", "--journal", str(journal)) == 0
    lines = journal.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert lines[0] == "# режим: без конвейера; такты -- полный цикл с fetch"
    assert lines[1].startswith("     0 -    2 - add R4, R4, R5")
    assert lines[2].startswith("     1 -    2 - halt")


def test_journal_shows_memory_and_register_changes(tmp_path: Path) -> None:
    image = tmp_path / "mem.bin"
    # addi R4, R0, 7; sw R4 по 0(R5); lw R6: в журнале видны обе памяти
    image.write_bytes(_image(
        I(mnemonic="addi", rd=4, rs1=0, imm=7),
        S(mnemonic="sw", rs2=4, base=5, off=0),
        I(mnemonic="lw", rd=6, rs1=5, imm=0),
        Halt(),
    ))
    journal = tmp_path / "j.txt"

    assert _run(image, "--no-pipeline", "--journal", str(journal)) == 7  # halt: R4 = 7 из addi
    lines = journal.read_text(encoding="utf-8").splitlines()
    assert "R4=7" in lines[1]
    assert "RAM[0] <- 0x00000007" in lines[2]
    assert "RAM[0] -> 0x00000007" in lines[3]
    assert "R6=7" in lines[3]  # дельта регистров в строке


def test_journal_pipeline_header(tmp_path: Path) -> None:
    image = tmp_path / "add.bin"
    image.write_bytes(_image(R(mnemonic="add", rd=4, rs1=4, rs2=5), Halt()))
    journal = tmp_path / "j.txt"

    assert _run(image, "--journal", str(journal)) == 0
    assert journal.read_text(encoding="utf-8").startswith("# режим: конвейер")


def test_max_ticks_pause_shows_in_flight(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    image = tmp_path / "lw.bin"
    image.write_bytes(_image(
        I(mnemonic="lw", rd=1, rs1=0, imm=0),
        Halt(),
    ))

    assert _run(image, "--no-pipeline", "--max-ticks", "1") == 124
    assert "команда = 0 (исполняется)" in capsys.readouterr().err


def test_no_pipeline_flag_ticks_in_journal(tmp_path: Path) -> None:
    image = tmp_path / "add.bin"
    image.write_bytes(_image(
        R(mnemonic="add", rd=4, rs1=4, rs2=5),
        Halt(),
    ))

    assert _run(image, "--no-pipeline", "--journal", str(tmp_path / "j.txt")) == 0
    lines = (tmp_path / "j.txt").read_text(encoding="utf-8").splitlines()
    # базовая машина: у каждой команды 2 такта (fetch + строка)
    assert lines[1].startswith("     0 -    2 - add")


def test_keyboard_interrupt_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ctrl+C во время ввода или прогона: чистый выход вместо трейсбека
    image = tmp_path / "halt.bin"
    image.write_bytes(_image(Halt()))

    def interrupt(argv: list[str] | None) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(machine_cli, "_main", interrupt)
    assert machine_cli.main([str(image)]) == 130


class _Tty(io.TextIOWrapper):
    def isatty(self) -> bool:
        return True


def test_interactive_tty_streams_output_per_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # tty без --input: вывод печатается в момент out, финальной записи нет
    image = tmp_path / "echo.bin"
    image.write_bytes(_image(
        In(rd=4, port=0),
        Out(rs=4, port=1),
        Halt(),
    ))

    out_buffer = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", _Tty(io.BytesIO(b"ab")))
    monkeypatch.setattr(sys, "stdout", _Tty(out_buffer))

    assert main([str(image)]) == ord("a")  # код выхода halt -- R4
    assert out_buffer.getvalue() == b"a"  # "b" программа не читала


def test_interactive_tty_without_input_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # программа без in: stdin не читается, но потоковый вывод работает
    image = tmp_path / "halt.bin"
    image.write_bytes(_image(
        I(mnemonic="addi", rd=4, rs1=0, imm=65),
        Out(rs=4, port=1),
        Halt(),
    ))

    out_buffer = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", _Tty(io.BytesIO(b"zzz")))
    monkeypatch.setattr(sys, "stdout", _Tty(out_buffer))

    assert main([str(image)]) == ord("A")
    assert out_buffer.getvalue() == b"A"


def test_console_sink_decodes_utf8_incrementally(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # одиночный байт многобайтового символа консольный слой Windows не принимает:
    # sink держит неполную последовательность и печатает при её завершении
    from src.machine.console import ConsoleSink

    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    sink = ConsoleSink(decode_utf8=True)

    sink.write(ord("H"))
    assert out.getvalue() == "H"
    for byte in "С".encode()[:-1]:
        sink.write(byte)
    assert out.getvalue() == "H"  # неполная последовательность держится
    sink.write("С".encode()[-1])
    assert out.getvalue() == "HС"


def test_console_sink_flush_replaces_dangling_byte(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.machine.console import ConsoleSink

    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    sink = ConsoleSink(decode_utf8=True)
    sink.write(0xD0)  # начало двухбайтового символа без продолжения
    sink.flush()
    assert out.getvalue() == "\ufffd"


def test_console_sink_raw_path_writes_exact_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # unix-путь: байты идут в stdout как есть, без декодирования и U+FFFD
    from src.machine.console import ConsoleSink

    out_buffer = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(out_buffer))
    sink = ConsoleSink(decode_utf8=False)

    sink.write(0xD0)  # невалидный UTF-8 -- но сырой путь его не интерпретирует
    sink.flush()
    assert out_buffer.getvalue() == b"\xd0"


def test_cli_module_entry_point(tmp_path: Path) -> None:
    image = tmp_path / "trap.bin"
    image.write_bytes(_image(Trap(code=1)))

    empty = image.parent / "empty.txt"
    empty.write_bytes(b"")
    result = subprocess.run(
        [sys.executable, "-m", "src.machine", str(image), "--no-pipeline", "--input", str(empty)],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        cwd=_ROOT,
        check=False,
    )
    assert result.returncode == 1
    assert "trap 1" in result.stderr.decode("utf-8")
