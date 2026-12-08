"""Конвейер: эквивалентность с машиной без конвейера, hazard, такты.

Эквивалентность -- архитектурное состояние (RF, RAM, PMIO) и причина
останова. Журнал сравнивается по реальным командам: пузыри -- слова без
адреса (pc = None) и в конвейерный журнал не попадают.
"""

import pytest

from src.isa import (
    TRAP_DIV_ZERO,
    TRAP_PORT,
    TRAP_RAM,
    TRAP_UNKNOWN_OPCODE,
    B,
    Halt,
    I,
    In,
    Instruction,
    J,
    Jr,
    Out,
    R,
    S,
    Trap,
    encode,
    pack_bin,
)
from src.machine.config import RAM_SIZE
from src.machine.datapath import MemSize
from src.machine.machine import Machine, StopKind
from src.machine.pipeline import Pipeline, PipelineMachine


def _words(*ins: Instruction) -> list[int]:
    return [encode(i) for i in ins]


def _run_both(
    words: list[int],
    *,
    input_tokens: list[int] | None = None,
    registers: dict[int, int] | None = None,
) -> tuple[Machine, PipelineMachine]:
    m = Machine(words, input_tokens=tuple(input_tokens or ()))
    p = PipelineMachine(words, input_tokens=tuple(input_tokens or ()))
    for addr, value in (registers or {}).items():
        m.dp.registers.write(addr, value)
        p.dp.registers.write(addr, value)
    m.run()
    p.run()
    return m, p


def _assert_equivalent(m: Machine, p: PipelineMachine) -> None:
    assert m.stop_kind is p.stop_kind
    assert m.trap_code == p.trap_code
    assert m.exit_code == p.exit_code
    assert m.dp.registers.values == p.dp.registers.values
    assert m.dp.pmio.output == p.dp.pmio.output
    assert m.dp.pmio.input_exhausted == p.dp.pmio.input_exhausted
    assert m.dp.ram.as_bytes() == p.dp.ram.as_bytes()  # вся RAM, не только низ


def _real(machine: Machine | PipelineMachine) -> list[tuple[int, str, tuple[str, ...]]]:
    return [(e.pc, e.mnemonic, e.ops) for e in machine.journal if e.pc >= 0]


def _assert_journal_same(m: Machine, p: PipelineMachine) -> None:
    assert _real(p) == _real(m)
    # срез регистров в журнале должен совпадать; такты не сверяются --
    # семантика разная: полный цикл у Machine, такты EX у конвейера
    assert [e.registers for e in p.journal if e.pc >= 0] == [
        e.registers for e in m.journal if e.pc >= 0
    ]


def test_equivalent_arithmetic() -> None:
    m, p = _run_both(_words(
        I(mnemonic="addi", rd=4, rs1=0, imm=5),
        I(mnemonic="addi", rd=5, rs1=0, imm=7),
        R(mnemonic="add", rd=6, rs1=4, rs2=5),
        R(mnemonic="mul", rd=7, rs1=6, rs2=6),
        R(mnemonic="slt", rd=8, rs1=4, rs2=5),
        Halt(),
    ))
    _assert_equivalent(m, p)
    assert p.dp.registers.read(7) == 144
    assert p.dp.registers.read(8) == 1
    _assert_journal_same(m, p)


def test_equivalent_memory_roundtrip() -> None:
    m, p = _run_both(_words(
        I(mnemonic="lui", rd=9, rs1=0, imm=0x1234),
        I(mnemonic="ori", rd=9, rs1=9, imm=0x569C),
        S(mnemonic="sw", rs2=9, base=0, off=64),
        I(mnemonic="lw", rd=4, rs1=0, imm=64),
        S(mnemonic="sb", rs2=9, base=0, off=70),
        I(mnemonic="lb", rd=5, rs1=0, imm=70),
        I(mnemonic="lbu", rd=6, rs1=0, imm=70),
        Halt(),
    ))
    _assert_equivalent(m, p)
    assert p.dp.registers.read(4) == 0x1234569C
    assert p.dp.registers.read(5) == 0xFFFFFF9C  # lb знаково расширил
    assert p.dp.registers.read(6) == 0x9C
    _assert_journal_same(m, p)


@pytest.mark.parametrize(("mnemonic", "a", "b"), [
    ("beq", 5, 5),
    ("beq", 5, 6),
    ("bne", 5, 6),
    ("bne", 5, 5),
])
def test_equivalent_branch(mnemonic: str, a: int, b: int) -> None:
    m, p = _run_both(
        _words(B(mnemonic=mnemonic, rs1=1, rs2=2, disp=2), Halt(), Halt(), Halt()),
        registers={1: a, 2: b},
    )
    _assert_equivalent(m, p)
    assert p.stop_kind is StopKind.HALT
    _assert_journal_same(m, p)


def test_equivalent_loop() -> None:
    m, p = _run_both(_words(
        I(mnemonic="addi", rd=1, rs1=0, imm=3),
        I(mnemonic="addi", rd=2, rs1=0, imm=0),
        R(mnemonic="add", rd=2, rs1=2, rs2=1),
        I(mnemonic="addi", rd=1, rs1=1, imm=-1),
        B(mnemonic="bne", rs1=1, rs2=0, disp=-3),  # назад на строку add
        Halt(),
    ))
    _assert_equivalent(m, p)
    assert p.dp.registers.read(2) == 6  # 3 + 2 + 1
    _assert_journal_same(m, p)


def test_equivalent_raw_dependency() -> None:
    m, p = _run_both(_words(
        I(mnemonic="addi", rd=5, rs1=0, imm=7),
        R(mnemonic="add", rd=6, rs1=5, rs2=5),
        Halt(),
    ))
    _assert_equivalent(m, p)
    assert p.dp.registers.read(6) == 14


def test_equivalent_call_ret() -> None:
    m, p = _run_both(_words(
        J(mnemonic="jal", disp=1),  # цель 2, link R1 = 1
        Halt(),
        I(mnemonic="addi", rd=4, rs1=4, imm=1),
        Jr(rs=1),  # возврат на halt
    ))
    _assert_equivalent(m, p)
    assert p.dp.registers.read(4) == 1
    assert p.stop_kind is StopKind.HALT
    _assert_journal_same(m, p)


def test_equivalent_io() -> None:
    m, p = _run_both(
        _words(In(rd=4, port=0), Out(rs=4, port=1), Halt()),
        input_tokens=[65],
    )
    _assert_equivalent(m, p)
    assert p.dp.pmio.output == [0x41]
    _assert_journal_same(m, p)


def test_equivalent_div_zero() -> None:
    m, p = _run_both(_words(
        I(mnemonic="addi", rd=2, rs1=0, imm=5),
        I(mnemonic="addi", rd=3, rs1=0, imm=0),
        R(mnemonic="div", rd=1, rs1=2, rs2=3),
        Halt(),
    ))
    _assert_equivalent(m, p)
    assert p.trap_code == TRAP_DIV_ZERO
    assert p.stop_kind is StopKind.TRAP
    _assert_journal_same(m, p)  # за trap-командой ничего не журналируется


def test_equivalent_trap_instruction() -> None:
    m, p = _run_both(_words(Trap(code=9), Halt()))
    _assert_equivalent(m, p)
    assert p.trap_code == 9
    _assert_journal_same(m, p)


def test_equivalent_unknown_opcode() -> None:
    m, p = _run_both([0x0F << 26, encode(Halt())])
    _assert_equivalent(m, p)
    assert p.trap_code == TRAP_UNKNOWN_OPCODE
    _assert_journal_same(m, p)  # отвергнутое Dispatch слово попадает в оба журнала


def test_equivalent_lw_fault() -> None:
    m, p = _run_both(_words(
        I(mnemonic="lui", rd=2, rs1=0, imm=16),  # 0x100000 = RAM_SIZE
        I(mnemonic="lw", rd=1, rs1=2, imm=0),
        Halt(),
    ))
    _assert_equivalent(m, p)
    assert p.trap_code == TRAP_RAM
    _assert_journal_same(m, p)


def test_equivalent_sw_unaligned() -> None:
    m, p = _run_both(
        _words(
            I(mnemonic="addi", rd=2, rs1=0, imm=6),
            S(mnemonic="sw", rs2=1, base=2, off=0),
            Halt(),
        ),
        registers={1: 0x11223344},
    )
    _assert_equivalent(m, p)
    assert p.trap_code == TRAP_RAM
    _assert_journal_same(m, p)


def test_equivalent_wrong_port() -> None:
    m, p = _run_both(_words(In(rd=4, port=2), Halt()))
    _assert_equivalent(m, p)
    assert p.trap_code == TRAP_PORT
    _assert_journal_same(m, p)


def test_equivalent_input_exhausted() -> None:
    m, p = _run_both(_words(In(rd=4, port=0), Halt()))
    _assert_equivalent(m, p)
    assert p.stop_kind is StopKind.INPUT_EXHAUSTED
    assert p.trap_code is None
    _assert_journal_same(m, p)


def test_halt_gates_dispatch_of_unknown_word() -> None:
    # неизвестное слово за halt не диспетчеризуется и не журналируется:
    # машина обязана остановиться по HALT, а не по trap от Dispatch
    m, p = _run_both(_words(Halt()) + [0x0F << 26])
    _assert_equivalent(m, p)
    assert p.stop_kind is StopKind.HALT
    assert [e.pc for e in p.journal] == [0]
    _assert_journal_same(m, p)


def test_input_exhausted_gates_dispatch_of_unknown_word() -> None:
    m, p = _run_both(_words(In(rd=4, port=0)) + [0x0F << 26])
    _assert_equivalent(m, p)
    assert p.stop_kind is StopKind.INPUT_EXHAUSTED
    assert p.trap_code is None
    assert [e.pc for e in p.journal] == [0]
    _assert_journal_same(m, p)


def test_trap_gates_dispatch_of_unknown_word() -> None:
    m, p = _run_both(_words(Trap(code=9)) + [0x0F << 26])
    _assert_equivalent(m, p)
    assert p.trap_code == 9
    assert p.stop_kind is StopKind.TRAP
    assert [e.pc for e in p.journal] == [0]
    _assert_journal_same(m, p)


def test_equivalent_fall_off_end() -> None:
    m, p = _run_both(_words(I(mnemonic="addi", rd=4, rs1=0, imm=1)))
    _assert_equivalent(m, p)
    assert p.stop_kind is StopKind.PC_OUT_OF_PROGRAM


def test_equivalent_jmp_out() -> None:
    m, p = _run_both(_words(J(mnemonic="jmp", disp=10)))
    _assert_equivalent(m, p)
    assert p.stop_kind is StopKind.PC_OUT_OF_PROGRAM


def test_equivalent_branch_out() -> None:
    m, p = _run_both(_words(
        I(mnemonic="addi", rd=1, rs1=0, imm=1),
        I(mnemonic="addi", rd=2, rs1=0, imm=1),
        B(mnemonic="beq", rs1=1, rs2=2, disp=1),  # цель 4 == длина программы
        Halt(),
    ))
    _assert_equivalent(m, p)
    assert p.stop_kind is StopKind.PC_OUT_OF_PROGRAM


def test_equivalent_real_zero_word() -> None:
    m, p = _run_both(_words(
        R(mnemonic="add", rd=0, rs1=0, rs2=0),  # кодируется нулевым словом
        I(mnemonic="addi", rd=4, rs1=0, imm=1),
        Halt(),
    ))
    _assert_equivalent(m, p)
    _assert_journal_same(m, p)
    assert any(e.pc == 0 and e.mnemonic == "add R0, R0, R0" for e in p.journal)


# такты: конвейер против машины без конвейера


def test_straight_line_is_faster() -> None:
    words = _words(*[I(mnemonic="addi", rd=4, rs1=4, imm=1) for _ in range(5)], Halt())
    m, p = _run_both(words)
    assert m.ticks == 12  # 6 команд x (fetch + строка)
    assert p.ticks == 8  # 2 такта заполнения + по 1 такту на команду


def test_taken_branch_penalty_is_two() -> None:
    words = _words(B(mnemonic="beq", rs1=1, rs2=2, disp=2), Halt(), Halt(), Halt())
    m_taken, p_taken = _run_both(words, registers={1: 5, 2: 5})
    m_not, p_not = _run_both(words, registers={1: 5, 2: 6})
    assert p_taken.ticks == 7
    assert p_not.ticks == 5
    assert p_taken.ticks - p_not.ticks == 2  # штраф взятого перехода
    assert m_taken.ticks == m_not.ticks == 5
    _assert_journal_same(m_taken, p_taken)
    _assert_journal_same(m_not, p_not)


def test_jmp_pipeline_ticks() -> None:
    m, p = _run_both(_words(J(mnemonic="jmp", disp=1), Halt(), Halt()))
    assert m.ticks == 4
    assert p.ticks == 6  # 2 такта заполнения + jmp + 2 пузыря + halt


def test_load_has_no_gain_alone() -> None:
    m, p = _run_both(_words(I(mnemonic="lw", rd=1, rs1=0, imm=4), Halt()))
    assert m.ticks == 5
    assert p.ticks == 5  # строка адреса столлит конвейер, fetch скрывается


# механика hazard на Pipeline напрямую


def test_stall_freezes_front_only() -> None:
    words = _words(I(mnemonic="lw", rd=1, rs1=2, imm=0), Halt())
    pipe = Pipeline(words)
    pipe.dp.registers.write(2, 8)
    pipe.dp.ram.write(8, 42, MemSize.WORD)
    pipe.tick()  # стартовый пузырь ушёл в EX
    pipe.tick()  # пузырь в EX, lw диспетчеризована
    row_addr = pipe.cu.mpc
    pipe.tick()  # строка адреса: busy -> столл
    assert pipe.pc == 2  # кольцо заморожено
    assert pipe.if_id.instr == words[1]  # IF/ID заморожена
    assert pipe.id_ex.instr == words[0]  # ID/EX заморожена
    assert pipe.cu.mpc == row_addr + 1  # mPC не заморожен
    assert pipe.dp.ar == 8
    pipe.tick()  # строка загрузки
    assert pipe.dp.registers.read(1) == 42
    assert len(pipe.retired) == 1
    assert (pipe.retired[0].pc, pipe.retired[0].ticks) == (0, 2)


def test_redirect_flushes_and_forces_nop() -> None:
    pipe = Pipeline(_words(J(mnemonic="jmp", disp=1), Halt(), Halt()))
    pipe.tick()
    pipe.tick()  # jmp диспетчеризована
    pipe.tick()  # строка jmp: redirect
    assert pipe.pc == 2  # кольцо получилo цель
    assert pipe.if_id.instr == 0 and pipe.id_ex.instr == 0  # flush
    assert pipe.cu.mpc == pipe.cu.nop_addr  # форс NOP-строки
    assert len(pipe.retired) == 1 and pipe.retired[0].pc == 0
    pipe.tick()  # NOP-строка
    pipe.tick()  # пузырь add из смытой защёлки
    pipe.tick()  # halt в EX
    assert pipe.halt_retired
    assert pipe.dp.registers.values == tuple([0] * 32)  # смытая ветка ничего не писала


def test_self_loop_never_stops() -> None:
    machine = PipelineMachine(_words(J(mnemonic="jmp", disp=-1)))
    for _ in range(9):  # 3 итерации по 3 такта
        machine.step()
    assert not machine.stopped
    assert machine.pipeline.pc == 0
    # на итерацию: строка jmp + NOP-строка + пузырь add
    assert machine.ticks == 9


# машинный уровень


def test_step_after_stop_raises() -> None:
    machine = PipelineMachine(_words(Halt()))
    machine.run()
    with pytest.raises(RuntimeError):
        machine.step()


def test_empty_program_stops_immediately() -> None:
    m = Machine([])
    m.run()
    p = PipelineMachine([])
    p.run()
    assert m.stop_kind is p.stop_kind is StopKind.PC_OUT_OF_PROGRAM
    assert m.ticks == 0 and p.ticks == 0


def test_dump_shows_architectural_pc_and_real_commands() -> None:
    p = PipelineMachine(_words(Halt()))
    p.step()  # такт заполнения: пузырь в EX не команда
    text = p.dump(paused=True)
    assert "PC      = 0x00000000" in text
    assert "пауза по лимиту тактов" in text
    assert "команда" not in text

    lw = PipelineMachine(_words(I(mnemonic="lw", rd=1, rs1=0, imm=0), Halt()))
    lw.step()
    lw.step()
    lw.step()  # lw в EX: адресная строка, регистр ещё не записан
    assert "команда = 0 (исполняется)" in lw.dump(paused=True)
    assert lw.dp.registers.read(1) == 0
    lw.run()
    assert f"PC      = {lw.dp.pc:#010x}" in lw.dump()

    out = PipelineMachine(_words(J(mnemonic="jmp", disp=3), Halt()))
    out.run()  # PC вне программы: слово за границей не попало в EX
    text = out.dump()
    assert "останов = PC вне программы" in text
    assert "команда" not in text


def test_pc_at_stops_matches_base() -> None:
    # halt: обе машины доводят PC до границы команд
    m, p = _run_both(_words(Halt()))
    assert m.dp.pc == p.dp.pc == 1
    # trap: обе оставляют PC на команде
    m, p = _run_both(_words(Trap(code=9)))
    assert m.dp.pc == p.dp.pc == 0
    # исчерпание входа: граница команды, как после halt
    m, p = _run_both(_words(In(rd=4, port=0)), input_tokens=[])
    assert m.stop_kind is p.stop_kind is StopKind.INPUT_EXHAUSTED
    assert m.dp.pc == p.dp.pc == 1
    # уход за пределы: PC остаётся на вышедшем адресе
    m, p = _run_both(_words(J(mnemonic="jmp", disp=3), Halt()))
    assert m.stop_kind is p.stop_kind is StopKind.PC_OUT_OF_PROGRAM
    assert m.dp.pc == p.dp.pc == 4
    # взятый переход: PC на цели (коммит pc_we, а не PC+1); невзятый -- на следующей
    taken = _run_both(_words(
        B(mnemonic="beq", rs1=1, rs2=2, disp=1), Halt(), Halt(),
    ), registers={1: 1, 2: 1})
    assert taken[0].dp.pc == taken[1].dp.pc == 3  # цель beq = 2, halt@2, граница = 3

    not_taken = _run_both(_words(
        B(mnemonic="beq", rs1=1, rs2=2, disp=1), Halt(), Halt(),
    ), registers={1: 1, 2: 2})
    assert not_taken[0].dp.pc == not_taken[1].dp.pc == 2  # граница после halt


def test_initial_state_and_dump() -> None:
    machine = PipelineMachine(_words(Halt()))
    assert machine.dp.registers.read(2) == RAM_SIZE  # SP при сбросе
    assert "останов = работает" in machine.dump()
    machine.run()
    text = machine.dump()
    assert f"такты   = {machine.ticks}" in text
    assert "halt (код завершения R4 = 0)" in text


def test_from_bin() -> None:
    data = pack_bin(
        b"\x2a\x00\x00\x00\x00\x00\x00\x00",
        [I(mnemonic="lw", rd=1, rs1=0, imm=0), Halt()],
    )
    machine = PipelineMachine.from_bin(data)
    machine.run()
    assert machine.stop_kind is StopKind.HALT
    assert machine.dp.registers.read(1) == 42
