"""Control Unit: микротесты всех команд -- CU + DataPath в связке.

Каждая программа гоняется фазами машинного цикла: fetch (tick_fetch),
Dispatch (start), микропрограмма (run_micro), граница команд (end_instruction --
PC <- PC+1, если микропрограмма не писала PC сама).
"""

import pytest

from src.isa import (
    OPCODE,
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
)
from src.machine.control_unit import (
    AluOp,
    ControlUnit,
    MicroWord,
    Signals,
    Transition,
)
from src.machine.datapath import DataPath, DrSource, MemSize


def _u(value: int) -> int:
    """32-битный шаблон знакового значения."""
    return value & 0xFFFFFFFF


def _sample(name: str) -> Instruction:
    """Инструкция-представитель для каждого мнемоники из OPCODE."""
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

def make_cu(*ins: Instruction) -> tuple[DataPath, ControlUnit]:
    dp = DataPath([encode(i) for i in ins])
    cu = ControlUnit()
    return dp, cu


def run_micro(dp: DataPath, cu: ControlUnit) -> None:
    """Микропрограмма по тактам до строки с transition = dispatch включительно.

    Trap обрывает микропрограмму: оставшиеся строки и финальный
    dispatch-такт не исполняются.
    """
    while cu.busy:
        cu.tick(dp)
    if dp.trap_code is None:
        cu.tick(dp)  # последняя строка, transition = dispatch


def run_command(dp: DataPath, cu: ControlUnit) -> None:
    """Фазы команды: fetch, Dispatch, микропрограмма, граница команд."""
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    dp.end_instruction()


def test_rom_first_row_is_add_and_nop_row() -> None:
    cu = ControlUnit()
    assert cu.word(0).signals.alu_op is AluOp.ADD
    assert cu.word(cu.nop_addr).signals == Signals()
    assert cu.word(cu.nop_addr).transition is Transition.DISPATCH


def test_zero_word_dispatches_to_add() -> None:
    dp = DataPath([0])
    cu = ControlUnit()
    dp.tick_fetch()
    cu.start(dp)
    assert cu.mpc == 0  # нулевое слово -- это add, его строка первая в ROM
    run_micro(dp, cu)
    assert dp.trap_code is None
    assert dp.registers.read(0) == 0


def test_nop_row_changes_nothing() -> None:
    dp, cu = make_cu(I(mnemonic="addi", rd=5, rs1=0, imm=1))
    dp.ram.write(0, 123, MemSize.WORD)
    cu.force_nop()  # force NOP-строки (redirect в конвейере делает то же)
    run_micro(dp, cu)
    assert (dp.pc, dp.ir, dp.ar) == (0, 0, 0)
    assert dp.registers.read(5) == 0
    assert dp.ram.read(0, MemSize.WORD) == 123
    assert dp.trap_code is None


def test_r_alu_commands() -> None:
    cases = [
        ("add", 10, _u(-5), 5),
        ("sub", 10, 10, 0),
        ("mul", 3, 4, 12),
        ("div", _u(-7), 2, _u(-3)),
        ("mod", _u(-7), 2, _u(-1)),
        ("and", 0xF0F0, 0xFF00, 0xF000),
        ("or", 0xF0F0, 0x0F0F, 0xFFFF),
        ("slt", _u(-1), 0, 1),
        ("seq", 7, 7, 1),
    ]
    for name, a, b, expected in cases:
        dp, cu = make_cu(R(mnemonic=name, rd=1, rs1=2, rs2=3))
        dp.registers.write(2, a)
        dp.registers.write(3, b)
        run_command(dp, cu)
        assert dp.registers.read(1) == expected, name
        assert dp.pc == 1


def test_addi_lui_ori() -> None:
    dp, cu = make_cu(
        I(mnemonic="addi", rd=5, rs1=0, imm=42),
        I(mnemonic="lui", rd=9, rs1=0, imm=0x1234),
        I(mnemonic="ori", rd=9, rs1=9, imm=0x5678),
    )
    run_command(dp, cu)
    assert dp.registers.read(5) == 42
    run_command(dp, cu)
    assert dp.registers.read(9) == 0x12340000
    run_command(dp, cu)
    assert dp.registers.read(9) == 0x12345678


def test_lw_sw_roundtrip() -> None:
    dp, cu = make_cu(I(mnemonic="lw", rd=9, rs1=2, imm=4), S(mnemonic="sw", rs2=9, base=2, off=8))
    dp.registers.write(2, 100)
    dp.ram.write(104, 0xDEADBEEF, MemSize.WORD)
    run_command(dp, cu)
    assert dp.registers.read(9) == 0xDEADBEEF
    assert dp.ar == 104
    run_command(dp, cu)
    assert dp.ram.read(108, MemSize.WORD) == 0xDEADBEEF
    assert dp.pc == 2


def test_lb_lbu_sb() -> None:
    dp, cu = make_cu(
        I(mnemonic="lb", rd=1, rs1=0, imm=5),
        I(mnemonic="lbu", rd=2, rs1=0, imm=5),
        S(mnemonic="sb", rs2=2, base=0, off=9),
    )
    dp.ram.write(5, 0x80, MemSize.BYTE)
    run_command(dp, cu)
    assert dp.registers.read(1) == _u(-128)
    run_command(dp, cu)
    assert dp.registers.read(2) == 0x80
    run_command(dp, cu)
    assert dp.ram.read(9, MemSize.BYTE) == 0x80


def test_beq_taken_and_not_taken() -> None:
    dp, cu = make_cu(B(mnemonic="beq", rs1=1, rs2=2, disp=3), Halt(), Halt(), Halt(), Halt())
    dp.registers.write(1, 5)
    dp.registers.write(2, 5)
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    assert dp.zero_flag is False  # SEQ: равны -> флаг снят
    assert dp.pc == 4  # переход взят: PC+1+3
    dp2, cu2 = make_cu(B(mnemonic="beq", rs1=1, rs2=2, disp=3), Halt())
    dp2.registers.write(1, 5)
    dp2.registers.write(2, 6)
    dp2.tick_fetch()
    cu2.start(dp2)
    run_micro(dp2, cu2)
    # zero_flag тут не проверяем: skip-строка (нулевое микрослово, add R0,R0,R0)
    # исполняется после сравнения и перетирает флаг -- он живёт один такт
    assert dp2.pc == 0  # skip-строка, PC не тронут


def test_bne_taken_and_not_taken() -> None:
    dp, cu = make_cu(B(mnemonic="bne", rs1=1, rs2=2, disp=3), Halt(), Halt(), Halt(), Halt())
    dp.registers.write(1, 5)
    dp.registers.write(2, 6)
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    assert dp.zero_flag is False  # SUB: не равны -> флаг снят
    assert dp.pc == 4
    dp2, cu2 = make_cu(B(mnemonic="bne", rs1=1, rs2=2, disp=3), Halt())
    dp2.registers.write(1, 5)
    dp2.registers.write(2, 5)
    dp2.tick_fetch()
    cu2.start(dp2)
    run_micro(dp2, cu2)
    assert dp2.pc == 0


def test_jmp_jal_jr() -> None:
    dp, cu = make_cu(J(mnemonic="jmp", disp=1000))
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    assert dp.pc == 1001

    dp, cu = make_cu(J(mnemonic="jal", disp=3), Halt(), Halt(), Halt(), Halt())
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    assert dp.pc == 4
    assert dp.registers.read(1) == 1

    dp, cu = make_cu(Jr(rs=5))
    dp.registers.write(5, 7)
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    assert dp.pc == 7


def test_in_out() -> None:
    dp = DataPath([encode(In(rd=4, port=0)), encode(Out(rs=4, port=1))], input_tokens=[65])
    cu = ControlUnit()
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    dp.end_instruction()
    assert dp.registers.read(4) == 65
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    assert dp.pmio.output == [0x41]


def test_in_wrong_port_traps_and_aborts() -> None:
    dp, cu = make_cu(In(rd=4, port=2))
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    assert dp.trap_code == 5
    assert cu.awaiting_dispatch


def test_trap_instruction_raises_code() -> None:
    dp, cu = make_cu(Trap(code=9))
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    assert dp.trap_code == 9


def test_unknown_opcode_traps() -> None:
    dp = DataPath([0x0F << 26])  # опкод 15 -- резерв
    cu = ControlUnit()
    dp.tick_fetch()
    cu.start(dp)
    assert dp.trap_code == TRAP_UNKNOWN_OPCODE
    assert cu.awaiting_dispatch


def test_halt_row_is_harmless() -> None:
    dp, cu = make_cu(Halt())
    dp.registers.write(4, 1)
    dp.tick_fetch()
    cu.start(dp)
    run_micro(dp, cu)
    assert dp.trap_code is None
    assert dp.registers.read(4) == 1


def test_trap_interrupts_microprogram() -> None:
    dp, cu = make_cu(I(mnemonic="lw", rd=9, rs1=2, imm=0))
    dp.registers.write(2, 1024 * 1024)  # вне RAM
    dp.tick_fetch()
    cu.start(dp)
    assert cu.busy  # строка адреса (NEXT) -- CU занят, EX освободится только после загрузки
    cu.tick(dp)
    assert dp.trap_code is None
    assert not cu.busy  # следующая строка -- финальная (DISPATCH)
    cu.tick(dp)  # строка загрузки: trap 2
    assert dp.trap_code == 2
    assert cu.awaiting_dispatch  # микропрограмма обрывается, дальше машинный цикл



def test_lw_sw_store_then_load() -> None:
    dp, cu = make_cu(S(mnemonic="sw", rs2=1, base=2, off=4), I(mnemonic="lw", rd=7, rs1=2, imm=4))
    dp.registers.write(2, 8)
    dp.registers.write(1, 0x11223344)
    run_command(dp, cu)
    assert dp.ram.read(12, MemSize.WORD) == 0x11223344
    run_command(dp, cu)
    assert dp.registers.read(7) == 0x11223344
    assert dp.pc == 2


def test_tick_before_start_raises() -> None:
    cu = ControlUnit()
    dp = DataPath([])
    with pytest.raises(ValueError):
        cu.tick(dp)
    with pytest.raises(ValueError):
        cu.word(-1)
    with pytest.raises(ValueError):
        cu.word(1 << 20)


def test_jz_row_without_addr_rejected() -> None:
    with pytest.raises(ValueError):
        MicroWord(transition=Transition.JZ)


@pytest.mark.parametrize("name", sorted(OPCODE))
def test_dispatch_knows_every_opcode(name: str) -> None:
    dp = DataPath([encode(_sample(name))])
    cu = ControlUnit()
    dp.tick_fetch()
    cu.start(dp)
    assert dp.trap_code is None  # Dispatch знает опкод
    assert not cu.awaiting_dispatch


def test_force_nop_with_trap_in_ir_does_not_trap() -> None:
    dp, cu = make_cu(Trap(code=9))
    dp.tick_fetch()  # в IR trap, но строка в mPC -- NOP (смытый IR)
    cu.force_nop()
    run_micro(dp, cu)
    assert dp.trap_code is None  # адресный гейт trap logic не дал подняться


def test_busy_levels() -> None:
    dp, cu = make_cu(I(mnemonic="lw", rd=9, rs1=2, imm=0))
    dp.tick_fetch()
    cu.start(dp)
    assert cu.busy  # строка адреса -- не финальная
    cu.tick(dp)
    assert not cu.busy  # строка загрузки -- финальная (dispatch)
    dp2, cu2 = make_cu(R(mnemonic="add", rd=1, rs1=2, rs2=3))
    dp2.tick_fetch()
    cu2.start(dp2)
    assert not cu2.busy  # однострочная микропрограмма сразу финальна
    assert not ControlUnit().redirect  # ждёт dispatch -- импульса нет


def test_jump_to_self_loop() -> None:
    dp, cu = make_cu(J(mnemonic="jmp", disp=-1))
    run_command(dp, cu)
    assert dp.pc == 0  # PC+1-1: граница не добавила лишний инкремент
    run_command(dp, cu)
    assert dp.pc == 0  # и снова на себя


def test_redirect_signal() -> None:
    dp, cu = make_cu(J(mnemonic="jmp", disp=5))
    dp.tick_fetch()
    cu.start(dp)
    assert cu.redirect  # jmp-строка перезаписывает PC
    run_micro(dp, cu)
    assert not cu.redirect  # после dispatch импульса нет

    dp, cu = make_cu(I(mnemonic="addi", rd=5, rs1=0, imm=1))
    dp.tick_fetch()
    cu.start(dp)
    assert not cu.redirect  # арифметика PC не трогает


def test_trap_in_intermediate_row_aborts_rest() -> None:
    class TrapMidCU(ControlUnit):
        """Синтетика: trap на будущей строке -- реальных таких микропрограмм нет."""

        def _build_rom(self) -> None:
            self._rom = [
                MicroWord(
                    Signals(mem_re=True, dr_sel=DrSource.RAM, rf_we=True),
                    Transition.NEXT,
                ),
                MicroWord(Signals(rf_we=True), Transition.DISPATCH),
            ]
            self._dispatch = {}
            self._nop_addr = 0

    dp = DataPath([])
    dp.ar = 1 << 30  # вне RAM -> fault
    dp.registers.write(1, 7)
    cu = TrapMidCU()
    cu.force_nop()  # mPC = 0, в обход пустого dispatch
    assert cu.busy
    run_micro(dp, cu)
    assert dp.trap_code == TRAP_RAM
    assert cu.awaiting_dispatch  # вторая строка не исполнилась
    assert dp.registers.read(1) == 7  # и запись из трапнувшей строки подавлена
