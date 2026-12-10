from pathlib import Path

import pytest

from src.isa import HP_REGISTER, TRAP_HEAP
from src.machine.config import RAM_SIZE
from src.machine.machine import Machine, StopKind
from src.translator.codegen import codegen
from src.translator.parser import parse, parse_text
from src.translator.semantic import check

_ROOT = Path(__file__).resolve().parents[2]


def _run(source: str, file_name: str) -> bytes:
    program = parse_text(source, file_name)
    result = check(program)
    assert not result.errors, result.errors
    machine = Machine.from_bin(codegen(program, result).binary)
    machine.run()
    return machine.output


def test_array_assignment_aliases_same_storage() -> None:
    assert _run(
        "int[] a = [0]; int[] b = a; a[0] += 1; println(b[0]);",
        "alias.ps",
    ) == b"1\n"


def test_system_array_stdlib_example() -> None:
    source = _ROOT / "examples" / "array_stdlib.ps"
    program = parse(str(source))
    result = check(program)
    assert not result.errors, result.errors

    machine = Machine.from_bin(codegen(program, result).binary)
    machine.run()

    assert machine.output == (
        b"true\n"
        b"[9, 2, 3]\n"
        b"[1, 2, 3]\n"
        b"[1, 2, 3]\n"
        b"true\n"
        b"[false, false]\n"
        b"[true, false]\n"
        b"[true, false]\n"
        b"[alpha, beta]\n"
    )


def test_array_copy_requires_equal_lengths_and_preserves_destination() -> None:
    assert _run(
        'include "stdlib.h"; '
        "int[] source = [1, 2]; int[] short = [9]; int[] long = [8, 7, 6]; "
        "println(copy_int_array(source, short)); println(short[0]); "
        "println(copy_int_array(source, long)); "
        "println(long[0]); println(long[1]); println(long[2]);",
        "copy_lengths.ps",
    ) == b"false\n9\nfalse\n8\n7\n6\n"


def test_string_inequality_negates_content_equality() -> None:
    assert _run(
        'str a = "same"; str b = "sa" + "me"; '
        "println(a == b); println(a != b); println(a == \"other\"); "
        "println(a != \"other\");",
        "string_inequality.ps",
    ) == b"true\nfalse\nfalse\ntrue\n"


@pytest.mark.parametrize("expression", ["\"\" + 1", "\"\" + -2147483648"])
def test_integer_to_string_traps_before_heap_stack_collision(expression: str) -> None:
    program = parse_text(f"println({expression});", "int_to_string_heap.ps")
    result = check(program)
    assert not result.errors, result.errors

    machine = Machine.from_bin(codegen(program, result).binary)
    machine.step()  # HP получает начальное значение из пролога
    machine.dp.registers.write(HP_REGISTER, RAM_SIZE - 1)
    machine.run()

    assert machine.stop_kind is StopKind.TRAP
    assert machine.trap_code == TRAP_HEAP
