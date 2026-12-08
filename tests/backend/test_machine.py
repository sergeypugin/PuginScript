"""Машина без конвейера: машинный цикл, остановы, журнал, дамп.

Такты считаются на полный цикл команды -- фаза fetch + микропрограмма
(требование docs/ISA.md, "Число тактов").
"""

import pytest

from src.isa import (
    OPCODE,
    TRAP_DIV_ZERO,
    TRAP_UNKNOWN_OPCODE,
    B,
    Halt,
    I,
    In,
    Instruction,
    ISAError,
    J,
    Jr,
    Out,
    R,
    S,
    Trap,
    decode,
    encode,
    mnemonic,
    pack_bin,
    unpack_bin,
)
from src.machine.config import RAM_SIZE
from src.machine.datapath import MemSize
from src.machine.machine import Machine, StopKind


def _sample(name: str) -> Instruction:
    """Инструкция-представитель для каждой мнемоники из OPCODE."""
    if name == "jr":
        return Jr(rs=1)
    if name == "in":
        return In(rd=1, port=0)
    if name == "out":
        return Out(rs=1, port=1)
    if name in ("beq", "bne"):
        return B(mnemonic=name, rs1=1, rs2=2, disp=0)
    if name in ("jmp", "jal"):
        return J(mnemonic=name, disp=0)
    if name == "trap":
        return Trap(code=1)
    if name == "halt":
        return Halt()
    if name in ("sw", "sb"):
        return S(mnemonic=name, rs2=1, base=0, off=0)
    if name in ("addi", "lui", "ori", "lw", "lb", "lbu"):
        return I(mnemonic=name, rd=1, rs1=0, imm=0)
    return R(mnemonic=name, rd=1, rs1=2, rs2=3)


@pytest.mark.parametrize("name", sorted(OPCODE))
def test_decode_roundtrip(name: str) -> None:
    ins = _sample(name)
    assert decode(encode(ins)) == ins
    assert mnemonic(decode(encode(ins))) == mnemonic(ins)


def test_decode_unknown_opcode_raises() -> None:
    with pytest.raises(ISAError):
        decode(0x0F << 26)  # опкод 15 -- резерв


def test_unpack_bin_roundtrip() -> None:
    static = b"\x2a\x00\x00\x00" + b"\x00" * 4
    code = [encode(I(mnemonic="addi", rd=4, rs1=0, imm=2)), encode(Halt())]
    data = pack_bin(static, [I(mnemonic="addi", rd=4, rs1=0, imm=2), Halt()])
    loaded_static, words = unpack_bin(data)
    assert loaded_static == static
    assert words == code


@pytest.mark.parametrize(("data", "message"), [
    (b"", "заголовка"),
    (b"\x02\x00\x00\x00\x00\x00", "не кратен"),
    (b"\x08\x00\x00\x00\x00\x00", "обрезан"),
    (b"\x00\x00\x00\x00\x01\x02", "не кратен"),
])
def test_unpack_bin_malformed(data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        unpack_bin(data)


def test_machine_initial_state() -> None:
    m = Machine([encode(Halt())], static=b"\x2a\x00\x00\x00")
    assert not m.stopped
    assert m.dp.registers.read(2) == RAM_SIZE  # SP = RAM_SIZE при сбросе
    assert m.dp.ram.read(0, MemSize.WORD) == 42  # статика по адресу 0
    assert m.ticks == 0


def test_run_to_halt_with_exact_ticks() -> None:
    m = Machine([
        encode(I(mnemonic="addi", rd=4, rs1=0, imm=5)),
        encode(I(mnemonic="addi", rd=5, rs1=0, imm=7)),
        encode(R(mnemonic="add", rd=6, rs1=4, rs2=5)),
        encode(Halt()),
    ])
    m.run()
    assert m.stop_kind is StopKind.HALT
    assert m.exit_code == 5  # код завершения halt -- R4
    assert m.dp.registers.read(6) == 12
    assert m.dp.pc == 4  # halt -- тоже граница команд: PC дошёл до PC+1
    # 3 команды по 2 такта (fetch + одна строка) + halt 2 такта
    assert m.ticks == 8
    assert [e.pc for e in m.journal] == [0, 1, 2, 3]
    assert [e.ticks for e in m.journal] == [2, 2, 2, 2]


def test_exit_code_from_r4() -> None:
    m = Machine([
        encode(I(mnemonic="addi", rd=4, rs1=0, imm=5)),
        encode(Halt()),
    ])
    m.run()
    assert m.stop_kind is StopKind.HALT
    assert m.exit_code == 5


def test_memory_ticks_and_journal_ops() -> None:
    m = Machine([
        encode(S(mnemonic="sw", rs2=1, base=0, off=64)),
        encode(I(mnemonic="lw", rd=7, rs1=0, imm=64)),
        encode(Halt()),
    ])
    m.dp.registers.write(1, 0x11223344)
    m.run()
    assert m.dp.ram.read(64, MemSize.WORD) == 0x11223344
    assert m.dp.registers.read(7) == 0x11223344
    assert m.ticks == 3 + 3 + 2  # sw: fetch+2, lw: fetch+2, halt: fetch+1
    sw_entry, lw_entry, halt_entry = m.journal
    assert sw_entry.ops == ("RAM[64] <- 0x11223344",)
    assert lw_entry.ops == ("RAM[64] -> 0x11223344",)
    assert halt_entry.ops == ()
    assert lw_entry.registers[7] == 0x11223344  # срез RF после команды


def test_branch_ticks_same_taken_or_not() -> None:
    taken = Machine([
        encode(B(mnemonic="beq", rs1=1, rs2=2, disp=2)),
        encode(Halt()),
        encode(Halt()),
        encode(Halt()),
    ])
    taken.dp.registers.write(1, 5)
    taken.dp.registers.write(2, 5)
    taken.run()
    assert taken.stop_kind is StopKind.HALT
    assert taken.ticks == 3 + 2  # beq: fetch+2, halt: fetch+1
    assert taken.dp.pc == 4  # граница после halt
    assert taken.journal[0].pc == 0  # в журнале адрес команды, не цель перехода

    not_taken = Machine([
        encode(B(mnemonic="beq", rs1=1, rs2=2, disp=2)),
        encode(Halt()),
        encode(Halt()),
        encode(Halt()),
    ])
    not_taken.dp.registers.write(1, 5)
    not_taken.dp.registers.write(2, 6)
    not_taken.run()
    assert not_taken.ticks == 3 + 2  # skip-строка стоит столько же
    assert not_taken.dp.pc == 2  # граница после halt
    assert not_taken.journal[0].pc == 0


def test_journal_pc_for_writing_pc_commands() -> None:
    m = Machine([
        encode(J(mnemonic="jmp", disp=0)),
        encode(Halt()),
        encode(Halt()),
    ])
    m.run()
    assert m.journal[0].pc == 0  # jmp уехал на 1, но запись журнала -- от адреса 0
    assert m.journal[0].mnemonic == "jmp 0"
    assert m.journal[1].pc == 1


def test_load_trace_shows_raw_byte() -> None:
    m = Machine([
        encode(I(mnemonic="lb", rd=1, rs1=0, imm=0)),
        encode(Halt()),
    ])
    m.dp.ram.write(0, 0x80, MemSize.BYTE)
    m.run()
    assert m.dp.registers.read(1) == 0xFFFFFF80  # в регистре знаковое расширение
    assert m.journal[0].ops == ("RAM[0] -> 0x80",)  # в журнале -- сырой байт


def test_div_by_zero_stops_with_trap() -> None:
    m = Machine([
        encode(R(mnemonic="div", rd=1, rs1=2, rs2=3)),
        encode(Halt()),
    ])
    m.dp.registers.write(2, 5)
    m.dp.registers.write(1, 7)
    m.run()
    assert m.stop_kind is StopKind.TRAP
    assert m.trap_code == TRAP_DIV_ZERO
    assert m.dp.registers.read(1) == 7  # результат не записан
    assert m.dp.pc == 0  # граница после trap не наступила
    assert m.journal[-1].mnemonic == "div R1, R2, R3"


def test_trap_instruction_stop() -> None:
    m = Machine([encode(Trap(code=9)), encode(Halt())])
    m.run()
    assert m.stop_kind is StopKind.TRAP
    assert m.trap_code == 9
    assert m.ticks == 2  # fetch + строка trap


def test_unknown_opcode_stops_with_trap6() -> None:
    m = Machine([0x0F << 26, encode(Halt())])
    m.run()
    assert m.stop_kind is StopKind.TRAP
    assert m.trap_code == TRAP_UNKNOWN_OPCODE
    assert m.ticks == 1  # только fetch: микропрограмма не запускалась
    assert "неизвестный опкод" in m.journal[-1].mnemonic


def test_input_exhausted_is_not_trap() -> None:
    m = Machine([encode(In(rd=4, port=0)), encode(Halt())])
    m.run()
    assert m.stop_kind is StopKind.INPUT_EXHAUSTED
    assert m.trap_code is None
    assert m.dp.pmio.input_exhausted


def test_in_out_program() -> None:
    m = Machine([
        encode(In(rd=4, port=0)),
        encode(Out(rs=4, port=1)),
        encode(Halt()),
    ], input_tokens=[65])
    m.run()
    assert m.stop_kind is StopKind.HALT
    assert m.dp.pmio.output == [0x41]
    io_ops = [op for entry in m.journal for op in entry.ops]
    assert io_ops == ["PMIO[0] -> 0x41", "PMIO[1] <- 0x41"]


def test_failed_accesses_are_journaled() -> None:
    m = Machine([
        encode(I(mnemonic="lw", rd=1, rs1=2, imm=0)),
        encode(Halt()),
    ])
    m.dp.registers.write(2, RAM_SIZE)  # lw мимо RAM -- trap 2, обращение в журнале
    m.run()
    assert m.stop_kind is StopKind.TRAP
    assert m.trap_code == 2
    assert m.journal[0].ops == (f"RAM[{RAM_SIZE}] чтение мимо памяти",)


def test_failed_io_accesses_are_journaled() -> None:
    m1 = Machine([encode(In(rd=2, port=0)), encode(Halt())])
    m1.run()  # in на пустом входе -- штатный останов по исчерпанию
    assert m1.stop_kind is StopKind.INPUT_EXHAUSTED
    assert m1.journal[0].ops == ("PMIO[0] вход исчерпан",)

    m2 = Machine([encode(Out(rs=2, port=3)), encode(Halt())])
    m2.dp.registers.write(2, 65)
    m2.run()
    assert m2.stop_kind is StopKind.TRAP
    assert m2.trap_code == 5
    assert m2.journal[0].ops == ("PMIO[3] порт недоступен",)


def test_pc_out_of_program() -> None:
    m = Machine([encode(J(mnemonic="jmp", disp=10))])  # цель 11 за программой
    m.run()
    assert m.stop_kind is StopKind.PC_OUT_OF_PROGRAM
    assert m.ticks == 2  # fetch + строка jmp


def test_step_self_loop_never_stops() -> None:
    m = Machine([encode(J(mnemonic="jmp", disp=-1))])
    for _ in range(3):
        m.step()
    assert m.stop_kind is None
    assert m.dp.pc == 0
    assert m.ticks == 6
    assert all(e.pc == 0 for e in m.journal)


def test_step_after_stop_raises() -> None:
    m = Machine([encode(Halt())])
    m.run()
    with pytest.raises(RuntimeError):
        m.step()


def test_from_bin_loads_static_and_code() -> None:
    data = pack_bin(
        b"\x2a\x00\x00\x00\x00\x00\x00\x00",
        [I(mnemonic="lw", rd=1, rs1=0, imm=0), Halt()],
    )
    m = Machine.from_bin(data)
    m.run()
    assert m.stop_kind is StopKind.HALT
    assert m.dp.registers.read(1) == 42  # первое слово статики


def test_static_too_big_rejected() -> None:
    with pytest.raises(ValueError, match="не помещается"):
        Machine([encode(Halt())], static=b"\x00" * (RAM_SIZE + 1))


def test_dump_contains_state() -> None:
    m = Machine([encode(Halt())])
    m.run()
    text = m.dump()
    assert f"такты   = {m.ticks}" in text
    assert "halt (код завершения R4 = 0)" in text
    assert "R2" in text  # регистры в дампе
    m2 = Machine([encode(Halt())])
    assert "останов = работает" in m2.dump()


def test_micro_step_pauses_mid_instruction() -> None:
    # lw: fetch-такт, такт адреса (AR защёлкивается), такт чтения памяти
    data = pack_bin(b"\x2a\x00\x00\x00\x00\x00\x00\x00", [I(mnemonic="lw", rd=1, rs1=0, imm=0), Halt()])
    m = Machine.from_bin(data)

    m.micro_step()  # fetch
    assert "команда = 0 (исполняется)" in m.dump()
    assert m.ticks == 1
    assert m.stop_kind is None

    m.micro_step()  # адрес: AR защёлкивается, состояние датапаса промежуточное
    assert "команда = 0 (исполняется)" in m.dump()
    assert m.ticks == 2
    assert m.dp.registers.read(1) == 0  # регистр ещё не записан

    m.step()  # остаток команды от промежуточного состояния
    assert "исполняется" not in m.dump()
    assert m.stop_kind is None
    assert m.dp.registers.read(1) == 42
    assert m.ticks == 3  # такт чтения памяти; fetch и адрес уже учтены

    m.step()  # halt: полный цикл с нуля
    assert m.stop_kind is StopKind.HALT
    assert m.ticks == 5
    assert len(m.journal) == 2


def test_micro_step_after_stop_raises() -> None:
    m = Machine([encode(Halt())])
    m.run()
    with pytest.raises(RuntimeError):
        m.micro_step()


def test_micro_step_dispatch_rejects_unknown_opcode() -> None:
    word = encode(Halt())  # вид команды, но опкод вне таблицы
    bad = (word & ~(0b111111 << 26)) | (0b011000 << 26)
    m = Machine([bad])
    m.micro_step()  # fetch: Dispatch отверг слово, такт один
    assert m.stop_kind is StopKind.TRAP
    assert m.trap_code == TRAP_UNKNOWN_OPCODE
    assert m.ticks == 1
    assert len(m.journal) == 1
