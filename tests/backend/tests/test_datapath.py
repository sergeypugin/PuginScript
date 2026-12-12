"""Дата-пас: юнит-тесты компонентов и микротесты инструкций по сигналам.

Микротесты подают сигналы списком руками, без CU: фаза fetch --
tick_fetch(), строки микропрограммы -- tick(Signals(...)). Сами строки --
это микрокод CU, продублированный сигналами (сам CU -- в test_control_unit).
Границу команд делает dp.end_instruction(), как машинный цикл.
"""

import pytest

from src.isa import (
    TRAP_DIV_ZERO,
    TRAP_PORT,
    TRAP_RAM,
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
    encode,
)
from src.machine.datapath import (
    PMIO,
    Alu,
    AluOp,
    DataPath,
    DrSource,
    Ext,
    Ext8to32,
    ExtOp,
    InstrMemory,
    LSource,
    MemSize,
    MemTarget,
    PcSource,
    Ram,
    Registers,
    RSource,
    Signals,
    WrAddrSource,
    WrSource,
)


def _u(value: int) -> int:
    """32-битный шаблон знакового значения."""
    return value & 0xFFFFFFFF


INT_MIN = _u(-(2 ** 31))


def make_dp(*ins: Instruction) -> DataPath:
    return DataPath([encode(i) for i in ins])


def boundary(dp: DataPath) -> None:
    """Граница команд: PC <- PC+1, если микропрограмма не писала PC."""
    dp.end_instruction()


def alu_row(op: AluOp) -> Signals:
    """R-формат: L = регистр 20-16, R = регистр 15-11."""
    return Signals(alu_op=op, rf_we=True)


def alu_imm_row(op: AluOp, ext: ExtOp) -> Signals:
    """I-формат: L = регистр 20-16, R = расширенный imm."""
    return Signals(alu_op=op, ext_op=ext, r_sel=RSource.EXT, rf_we=True)


def mem_addr_row() -> Signals:
    """Адрес памяти: Base + Off -> AR (L = регистр 20-16, R = imm от Ext)."""
    return Signals(r_sel=RSource.EXT, ar_we=True)


def load_row(size: MemSize) -> Signals:
    return Signals(
        mem_re=True,
        mem_target=MemTarget.RAM,
        dr_sel=DrSource.RAM,
        rf_we=True,
        size=size,
    )


def store_row(size: MemSize) -> Signals:
    """Значение -- регистр из поля 25-21 через MUX DR (dr_sel=RF)."""
    return Signals(
        mem_we=True,
        mem_target=MemTarget.RAM,
        dr_sel=DrSource.RF,
        size=size,
    )


def compare_row(op: AluOp) -> Signals:
    """Строка сравнения beq/bne: у B-формата Rs1 в поле 25-21, Rs2 в поле 20-16."""
    return Signals(l_sel=LSource.REG_25_21, r_sel=RSource.REG_20_16, alu_op=op)


def branch_row() -> Signals:
    """Цель перехода: PC+1 + Disp -> PC."""
    return Signals(
        l_sel=LSource.INC,
        r_sel=RSource.EXT,
        alu_op=AluOp.ADD,
        ps_sel=PcSource.ALU,
        pc_we=True,
    )


def jal_row() -> Signals:
    return Signals(
        l_sel=LSource.INC,
        r_sel=RSource.EXT,
        alu_op=AluOp.ADD,
        ps_sel=PcSource.ALU,
        pc_we=True,
        rf_we=True,
        wr_sel=WrSource.INC,
        wr_addr_sel=WrAddrSource.RA,
    )


def jr_row() -> Signals:
    return Signals(ps_sel=PcSource.REG, pc_we=True)


def in_row() -> Signals:
    return Signals(
        mem_re=True,
        mem_target=MemTarget.PMIO,
        rf_we=True,
        wr_sel=WrSource.PMIO,
    )


def out_row() -> Signals:
    return Signals(mem_we=True, mem_target=MemTarget.PMIO)


def test_registers_basic() -> None:
    rf = Registers()
    rf.write(5, 42)
    assert rf.read(5) == 42
    rf.write(0, 123)
    assert rf.read(0) == 0  # R0 константный ноль
    with pytest.raises(ValueError):
        rf.read(32)
    with pytest.raises(ValueError):
        rf.read(-1)
    with pytest.raises(ValueError):
        rf.write(32, 1)
    with pytest.raises(ValueError):
        rf.write(-1, 1)


@pytest.mark.parametrize(("addr", "write_addr", "rf_we", "expected"), [
    (7, 7, True, 99),  # RAW-байпас: читается то, что пишется в этот такт
    (7, 7, False, 1),  # без rf_we байпаса нет
    (8, 7, True, 0),   # чужой регистр читает старое
    (0, 0, True, 0),   # на R0 байпас не действует
])
def test_register_bypass(addr: int, write_addr: int, rf_we: bool, expected: int) -> None:
    rf = Registers()
    rf.write(7, 1)
    assert rf.read_bypassed(addr, write_addr, 99, rf_we) == expected


@pytest.mark.parametrize(("op", "lhs", "rhs", "result", "zero", "div_zero"), [
    (AluOp.ADD, 1, 2, 3, False, False),
    (AluOp.ADD, 0xFFFFFFFF, 1, 0, True, False),  # арифметика заворачивается
    (AluOp.SUB, 5, 5, 0, True, False),
    (AluOp.SUB, 3, 5, 0xFFFFFFFE, False, False),
    (AluOp.MUL, 3, 4, 12, False, False),
    (AluOp.MUL, _u(-3), 4, _u(-12), False, False),
    (AluOp.MUL, 0x10000, 0x10000, 0, True, False),  # старшая половина теряется
    (AluOp.DIV, 7, 2, 3, False, False),
    (AluOp.DIV, _u(-7), 2, _u(-3), False, False),  # округление к нулю
    (AluOp.DIV, 7, _u(-2), _u(-3), False, False),
    (AluOp.DIV, INT_MIN, _u(-1), INT_MIN, False, False),
    (AluOp.DIV, 5, 0, 0, True, True),
    (AluOp.MOD, 7, 2, 1, False, False),
    (AluOp.MOD, _u(-7), 2, _u(-1), False, False),  # остаток со знаком делимого
    (AluOp.MOD, 7, _u(-2), 1, False, False),
    (AluOp.MOD, INT_MIN, _u(-1), 0, True, False),
    (AluOp.MOD, 5, 0, 0, True, True),
    (AluOp.AND, 0b1100, 0b1010, 0b1000, False, False),
    (AluOp.OR, 0b1100, 0b1010, 0b1110, False, False),
    (AluOp.SLT, _u(-1), 1, 1, False, False),  # сравнение знаковое
    (AluOp.SLT, 1, _u(-1), 0, True, False),
    (AluOp.SLT, 5, 5, 0, True, False),
    (AluOp.SEQ, 5, 5, 1, False, False),
    (AluOp.SEQ, 5, 6, 0, True, False),
])
def test_alu_execute(
    op: AluOp, lhs: int, rhs: int, result: int, zero: bool, div_zero: bool,
) -> None:
    assert Alu().execute(op, lhs, rhs) == (result, zero, div_zero)


@pytest.mark.parametrize(("ext_op", "ir", "expected"), [
    (ExtOp.SIGNED, 0xFFFF, 0xFFFFFFFF),
    (ExtOp.SIGNED, 0x7FFF, 0x7FFF),
    (ExtOp.SIGNED, 0x8000, 0xFFFF8000),
    (ExtOp.ZERO, 0xFFFF, 0xFFFF),
    (ExtOp.HI, 0x1234, 0x12340000),
    (ExtOp.SIGNED26, 100, 100),
    (ExtOp.SIGNED26, 0x03FFFFFF, 0xFFFFFFFF),
    (ExtOp.SIGNED26, 0x02000000, 0xFE000000),
    (ExtOp.SIGNED, 0x02000000, 0),  # imm16 не читает поле Disp26
])
def test_ext_convert(ext_op: ExtOp, ir: int, expected: int) -> None:
    assert Ext().convert(ext_op, ir) == expected


@pytest.mark.parametrize(("size", "value", "expected"), [
    (MemSize.WORD, 0xDEADBEEF, 0xDEADBEEF),
    (MemSize.BYTE, 0x80, 0x80),
    (MemSize.SBYTE, 0x80, 0xFFFFFF80),
    (MemSize.SBYTE, 0x7F, 0x7F),
])
def test_ext832_to_reg(size: MemSize, value: int, expected: int) -> None:
    assert Ext8to32.to_reg(size, value) == expected


def test_ram_word_little_endian_and_load() -> None:
    ram = Ram(size=64)
    ram.write(8, 0x11223344, MemSize.WORD)
    assert ram.read(8, MemSize.WORD) == 0x11223344
    assert ram.read(8, MemSize.BYTE) == 0x44  # младший байт по меньшему адресу
    assert ram.read(11, MemSize.BYTE) == 0x11
    ram.write(3, 0x1FF, MemSize.BYTE)  # запись байта режет старшие биты
    assert ram.read(3, MemSize.BYTE) == 0xFF
    ram.write(0, 0xFF, MemSize.BYTE)
    assert ram.read(0, MemSize.WORD) == 0xFF0000FF
    ram.load(0, b"\x2a\x00\x00\x00")  # статика из .bin затирает слово
    assert ram.read(0, MemSize.WORD) == 42


@pytest.mark.parametrize(("addr", "size"), [
    (2, MemSize.WORD),  # невыровненное слово
    (1, MemSize.WORD),
    (-4, MemSize.WORD),  # отрицательный адрес
    (64, MemSize.BYTE),  # байт ровно за концом
])
def test_ram_faulted_access(addr: int, size: MemSize) -> None:
    ram = Ram(size=64)
    assert ram.read(addr, size) == 0
    assert ram.fault
    ram.write(addr, 0x11223344, size)
    assert ram.fault
    assert ram.read(0, MemSize.WORD) == 0  # fault-запись не дошла


def test_ram_word_crossing_end_faults() -> None:
    ram = Ram(size=65)
    ram.write(64, 0x11223344, MemSize.WORD)  # слово 64..67 не помещается
    assert ram.fault
    assert ram.read(64, MemSize.WORD) == 0
    ram.write(62, 5, MemSize.WORD)
    assert ram.fault
    assert ram.read(60, MemSize.WORD) == 0


def test_ram_last_valid_addresses() -> None:
    ram = Ram(size=64)
    ram.write(60, 0x11223344, MemSize.WORD)  # последнее валидное слово
    assert not ram.fault
    ram.write(63, 7, MemSize.BYTE)  # последний валидный байт
    assert not ram.fault
    assert ram.read(63, MemSize.BYTE) == 7


def test_pmio_fifo_input_and_exhaustion() -> None:
    pmio = PMIO([65, 66])
    assert pmio.read(0) == 65
    assert pmio.read(0) == 66
    assert not pmio.fault
    assert pmio.read(0) == 0  # опустевший вход -- не fault
    assert pmio.input_exhausted
    assert not pmio.fault


def test_pmio_lazy_input_and_exhaustion() -> None:
    # источник может быть ленивым (stdin в терминале): исчерпание -- StopIteration
    pmio = PMIO(iter([65, 66]))
    assert pmio.read(0) == 65
    assert pmio.read(0) == 66
    assert pmio.read(0) == 0
    assert pmio.input_exhausted


def test_pmio_output_sink_called_per_write() -> None:
    seen: list[int] = []
    pmio = PMIO([65])
    pmio.output_sink = seen.append  # назначается после конструирования: так делает CLI
    pmio.write(1, 0x141)
    pmio.write(1, 10)
    assert pmio.output == [0x41, 10]
    assert seen == [0x41, 10]  # sink получает те же младшие байты, что и буфер


def test_pmio_output_low_bytes_and_wrong_port() -> None:
    pmio = PMIO()
    pmio.write(1, 0x141)
    pmio.write(1, 10)
    assert pmio.output == [0x41, 10]  # в порт уходит младший байт
    pmio.read(1)
    assert pmio.fault
    pmio.read(2)
    assert pmio.fault
    pmio.write(0, 65)
    assert pmio.fault
    pmio.write(2, 65)
    assert pmio.fault
    assert pmio.output == [0x41, 10]  # чужой порт не пишется


def test_imem() -> None:
    imem = InstrMemory([1, 2, 3])
    assert imem.read(0) == 1
    assert imem.read(2) == 3
    assert imem.read(3) == 0  # вне программы -- нулевое слово
    assert imem.read(-1) == 0
    imem.load([9])  # загрузка заменяет образ
    assert imem.read(0) == 9


def test_fetch_uses_ir_we_without_changing_pc() -> None:
    ins = I(mnemonic="addi", rd=5, rs1=0, imm=42)
    dp = make_dp(ins)
    dp.ir = encode(I(mnemonic="addi", rd=1, rs1=0, imm=7))
    dp.tick_fetch(Signals(ir_we=False))
    assert dp.ir == encode(I(mnemonic="addi", rd=1, rs1=0, imm=7))
    dp.tick_fetch(Signals(ir_we=True))
    assert dp.ir == encode(ins)
    assert dp.pc == 0


def test_ir_we_generic_row() -> None:
    ins = I(mnemonic="addi", rd=5, rs1=0, imm=42)
    dp = make_dp(ins)
    dp.tick(Signals(ir_we=True, pc_we=True))
    assert dp.ir == encode(ins)
    assert dp.pc == 1


@pytest.mark.parametrize(("imm", "expected"), [
    (42, 42),
    (-1, 0xFFFFFFFF),
    (0x7FFF, 0x7FFF),
])
def test_addi(imm: int, expected: int) -> None:
    dp = make_dp(I(mnemonic="addi", rd=5, rs1=0, imm=imm))
    dp.tick_fetch()
    dp.tick(alu_imm_row(AluOp.ADD, ExtOp.SIGNED))
    assert dp.registers.read(5) == expected
    assert dp.pc == 0  # PC инкрементирует машинный цикл, не строка
    boundary(dp)
    assert dp.pc == 1


@pytest.mark.parametrize(("mnemonic", "op", "a", "b", "expected"), [
    ("add", AluOp.ADD, 10, 3, 13),
    ("sub", AluOp.SUB, 10, 3, 7),
    ("sub", AluOp.SUB, 7, 7, 0),
    ("mul", AluOp.MUL, 6, 7, 42),
    ("div", AluOp.DIV, _u(-7), 2, _u(-3)),
    ("mod", AluOp.MOD, _u(-7), 2, _u(-1)),
    ("and", AluOp.AND, 0xF0F0, 0xFF00, 0xF000),
    ("or", AluOp.OR, 0xF0F0, 0x0F0F, 0xFFFF),
    ("slt", AluOp.SLT, _u(-1), 0, 1),
    ("slt", AluOp.SLT, 5, _u(-5), 0),
    ("seq", AluOp.SEQ, 7, 7, 1),
])
def test_r_microtest(
    mnemonic: str, op: AluOp, a: int, b: int, expected: int,
) -> None:
    dp = make_dp(R(mnemonic=mnemonic, rd=1, rs1=2, rs2=3))
    dp.registers.write(2, a)
    dp.registers.write(3, b)
    dp.tick_fetch()
    dp.tick(alu_row(op))
    assert dp.registers.read(1) == expected
    assert dp.zero_flag is (expected == 0)  # флаг -- свежий, от этой же ALU


@pytest.mark.parametrize(("mnemonic", "op"), [
    ("div", AluOp.DIV),
    ("mod", AluOp.MOD),
])
def test_div_mod_by_zero_traps(mnemonic: str, op: AluOp) -> None:
    dp = make_dp(R(mnemonic=mnemonic, rd=1, rs1=2, rs2=3))
    dp.registers.write(2, 5)
    dp.registers.write(1, 7)
    dp.tick_fetch()
    dp.tick(alu_row(op))
    assert dp.trap_code == TRAP_DIV_ZERO
    assert dp.registers.read(1) == 7  # trap подавляет запись результата
    dp.tick(Signals())
    assert dp.trap_code is None  # trap_code живёт один такт


def test_lui_ori_build_constant() -> None:
    dp = make_dp(
        I(mnemonic="lui", rd=9, rs1=0, imm=0x1234),
        I(mnemonic="ori", rd=9, rs1=9, imm=0x5678),
    )
    dp.tick_fetch()
    dp.tick(alu_imm_row(AluOp.ADD, ExtOp.HI))
    assert dp.registers.read(9) == 0x12340000
    boundary(dp)
    dp.tick_fetch()
    dp.tick(alu_imm_row(AluOp.OR, ExtOp.ZERO))
    assert dp.registers.read(9) == 0x12345678


@pytest.mark.parametrize(("mnemonic", "size", "off", "stored", "expected", "rd"), [
    ("lw", MemSize.WORD, 4, 0xDEADBEEF, 0xDEADBEEF, 9),
    ("lw", MemSize.WORD, -4, 77, 77, 9),  # отрицательное смещение
    ("lb", MemSize.SBYTE, 5, 0x80, 0xFFFFFF80, 1),  # знаковое расширение
    ("lbu", MemSize.BYTE, 5, 0x80, 0x80, 2),  # нулевое расширение
    ("lbu", MemSize.BYTE, 5, 0x7F, 0x7F, 2),
])
def test_loads(
    mnemonic: str, size: MemSize, off: int, stored: int, expected: int, rd: int,
) -> None:
    dp = make_dp(I(mnemonic=mnemonic, rd=rd, rs1=2, imm=off))
    dp.registers.write(2, 8)
    addr = 8 + off
    dp.ram.write(addr, stored, MemSize.WORD if size is MemSize.WORD else MemSize.BYTE)
    dp.tick_fetch()
    dp.tick(mem_addr_row())
    assert dp.ar == addr
    dp.tick(load_row(size))
    assert dp.registers.read(rd) == expected


def test_load_to_r0_ignored() -> None:
    dp = make_dp(I(mnemonic="lw", rd=0, rs1=2, imm=0))
    dp.ram.write(8, 0x12345678, MemSize.WORD)
    dp.tick_fetch()
    dp.tick(mem_addr_row())
    dp.tick(load_row(MemSize.WORD))
    assert dp.registers.read(0) == 0


def test_sw_word() -> None:
    dp = make_dp(S(mnemonic="sw", rs2=1, base=2, off=4))
    dp.registers.write(2, 8)
    dp.registers.write(1, 0x11223344)
    dp.tick_fetch()
    dp.tick(mem_addr_row())
    assert dp.ar == 12
    dp.tick(store_row(MemSize.WORD))
    assert dp.ram.read(12, MemSize.WORD) == 0x11223344


def test_sb_writes_single_byte() -> None:
    dp = make_dp(S(mnemonic="sb", rs2=1, base=2, off=5))
    dp.registers.write(2, 8)
    dp.registers.write(1, 0xAABBCC44)
    dp.ram.write(12, 0xFFFFFFFF, MemSize.WORD)  # байты 12..15
    dp.tick_fetch()
    dp.tick(mem_addr_row())  # ar = 8 + 5 = 13
    dp.tick(store_row(MemSize.BYTE))
    assert dp.ram.read(13, MemSize.BYTE) == 0x44  # только младший байт
    assert dp.ram.read(12, MemSize.BYTE) == 0xFF  # соседние байты не тронуты
    assert dp.ram.read(14, MemSize.BYTE) == 0xFF


def test_sw_unaligned_traps() -> None:
    dp = make_dp(S(mnemonic="sw", rs2=1, base=2, off=2))
    dp.registers.write(2, 8)
    dp.registers.write(1, 1)
    dp.tick_fetch()
    dp.tick(mem_addr_row())
    dp.tick(store_row(MemSize.WORD))
    assert dp.trap_code == TRAP_RAM
    assert dp.ram.read(8, MemSize.WORD) == 0  # запись не дошла


def test_lw_out_of_range_traps() -> None:
    dp = make_dp(I(mnemonic="lw", rd=9, rs1=2, imm=0))
    dp.registers.write(2, 1024 * 1024)
    dp.registers.write(9, 5)
    dp.tick_fetch()
    dp.tick(mem_addr_row())
    dp.tick(load_row(MemSize.WORD))
    assert dp.trap_code == TRAP_RAM
    assert dp.registers.read(9) == 5  # trap подавляет запись загруженного


def test_trap_suppresses_pc_ar_rf_commit() -> None:
    dp = make_dp(R(mnemonic="add", rd=1, rs1=2, rs2=3))
    dp.registers.write(1, 7)
    dp.registers.write(2, 99)
    dp.ar = 1024 * 1024  # вне RAM
    dp.tick_fetch()
    row = Signals(mem_re=True, ar_we=True, pc_we=True, rf_we=True, ps_sel=PcSource.REG)
    dp.tick(row)
    assert dp.trap_code == TRAP_RAM
    assert dp.pc == 0  # PC <- 99 не защёлкнулся
    assert dp.ar == 1024 * 1024  # AR <- 0 не защёлкнулся
    assert dp.registers.read(1) == 7


@pytest.mark.parametrize(("mnemonic", "op", "a", "b", "disp", "expected_pc"), [
    ("beq", AluOp.SEQ, 5, 5, 3, 4),  # равны -- переход взят
    ("beq", AluOp.SEQ, 5, 6, 3, 0),  # не равны -- skip-строка, PC не тронут
    ("bne", AluOp.SUB, 5, 6, 3, 4),
    ("bne", AluOp.SUB, 5, 5, 3, 0),
])
def test_branch_microtest(
    mnemonic: str, op: AluOp, a: int, b: int, disp: int, expected_pc: int,
) -> None:
    dp = make_dp(B(mnemonic=mnemonic, rs1=1, rs2=2, disp=disp))
    dp.registers.write(1, a)
    dp.registers.write(2, b)
    dp.tick_fetch()
    dp.tick(compare_row(op))
    # jz решается по zero_flag в том же такте: zero_flag = "не равно"
    assert dp.zero_flag is ((a != b) if op is AluOp.SEQ else (a == b))
    if expected_pc != 0:
        dp.tick(branch_row())
    else:
        dp.tick(Signals())  # skip-строка
    assert dp.pc == expected_pc


def test_branch_negative_disp() -> None:
    code: list[Instruction] = [Halt()] * 5
    code.append(B(mnemonic="beq", rs1=1, rs2=2, disp=-2))
    dp = make_dp(*code)
    dp.pc = 5
    dp.registers.write(1, 1)
    dp.registers.write(2, 1)
    dp.tick_fetch()
    dp.tick(compare_row(AluOp.SEQ))
    dp.tick(branch_row())
    assert dp.pc == 4  # (5+1) - 2


def test_jmp_forward_and_backward() -> None:
    dp = make_dp(J(mnemonic="jmp", disp=1000))
    dp.tick_fetch()
    dp.tick(branch_row())
    assert dp.pc == 1001  # PC+1 + Disp
    code: list[Instruction] = [Halt()] * 10
    code.append(J(mnemonic="jmp", disp=-8))
    dp = make_dp(*code)
    dp.pc = 10
    dp.tick_fetch()
    dp.tick(branch_row())
    assert dp.pc == 3


def test_jal_writes_link_and_jumps() -> None:
    dp = make_dp(J(mnemonic="jal", disp=3))
    dp.tick_fetch()
    dp.tick(jal_row())
    assert dp.pc == 4
    assert dp.registers.read(1) == 1  # link = PC+1 в R1


def test_write_address_source_selects_fixed_ra() -> None:
    dp = make_dp(I(mnemonic="addi", rd=7, rs1=0, imm=42))
    dp.tick_fetch()
    dp.tick(Signals(
        r_sel=RSource.EXT,
        rf_we=True,
        wr_addr_sel=WrAddrSource.RA,
    ))
    assert dp.registers.read(1) == 42
    assert dp.registers.read(7) == 0


def test_jr() -> None:
    dp = make_dp(Jr(rs=5))
    dp.registers.write(5, 7)
    dp.tick_fetch()
    dp.tick(jr_row())
    assert dp.pc == 7


def test_in_reads_port_bytes() -> None:
    dp = DataPath([encode(In(rd=4, port=0)), encode(In(rd=4, port=0))], input_tokens=[65, 66])
    dp.tick_fetch()
    dp.tick(in_row())
    assert dp.registers.read(4) == 65
    boundary(dp)
    dp.tick_fetch()
    dp.tick(in_row())
    assert dp.registers.read(4) == 66


def test_in_empty_input_exhausts() -> None:
    dp = DataPath([encode(In(rd=4, port=0))])
    dp.tick_fetch()
    dp.tick(in_row())
    assert dp.pmio.input_exhausted
    assert dp.registers.read(4) == 0
    assert dp.trap_code is None  # исчерпание -- не trap, остановит машинный цикл


def test_in_wrong_port_traps() -> None:
    dp = make_dp(In(rd=4, port=2))
    dp.registers.write(4, 3)
    dp.tick_fetch()
    dp.tick(in_row())
    assert dp.trap_code == TRAP_PORT
    assert dp.registers.read(4) == 3  # trap подавляет запись


def test_pmio_read_strobed_by_mem_re() -> None:
    dp = DataPath([encode(In(rd=4, port=0))], input_tokens=[65])
    dp.tick_fetch()
    dp.tick(Signals(wr_sel=WrSource.PMIO, rf_we=True))  # без mem_re порт молчит
    assert dp.registers.read(4) == 0
    dp.tick(in_row())
    assert dp.registers.read(4) == 65


def test_memory_target_is_controlled_by_signal() -> None:
    dp = DataPath([encode(I(mnemonic="addi", rd=4, rs1=0, imm=0))], input_tokens=[65])
    dp.ram.write(0, 99, MemSize.WORD)
    dp.tick_fetch()
    dp.tick(Signals(
        mem_re=True,
        mem_target=MemTarget.PMIO,
        wr_sel=WrSource.PMIO,
        rf_we=True,
    ))
    assert dp.registers.read(4) == 65

    dp = DataPath([encode(In(rd=4, port=0))])
    dp.ram.write(0, 99, MemSize.WORD)
    dp.tick_fetch()
    dp.tick(Signals(mem_re=True, mem_target=MemTarget.RAM, dr_sel=DrSource.RAM, rf_we=True))
    assert dp.registers.read(4) == 99


def test_out_writes_port_byte() -> None:
    dp = make_dp(Out(rs=4, port=1))
    dp.registers.write(4, 0x141)
    dp.tick_fetch()
    dp.tick(out_row())
    assert dp.pmio.output == [0x41]
    assert dp.trap_code is None
    assert dp.ram.read(0, MemSize.WORD) == 0  # out не трогает RAM


def test_out_wrong_port_traps() -> None:
    dp = make_dp(Out(rs=4, port=0))
    dp.registers.write(4, 65)
    dp.tick_fetch()
    dp.tick(out_row())
    assert dp.trap_code == TRAP_PORT


def test_nop_row_changes_nothing() -> None:
    dp = make_dp(I(mnemonic="addi", rd=5, rs1=0, imm=42))
    dp.ram.write(0, 123, MemSize.WORD)
    dp.tick_fetch()
    before = (dp.pc, dp.ir, dp.ar)
    dp.tick(Signals())
    assert (dp.pc, dp.ir, dp.ar) == before
    assert dp.registers.read(5) == 0
    assert dp.ram.read(0, MemSize.WORD) == 123
    assert dp.trap_code is None


def test_single_port_ram_conflict_detected() -> None:
    dp = make_dp(Halt())
    with pytest.raises(ValueError):
        dp.tick(Signals(mem_we=True, mem_re=True))


def test_mini_program_sum_and_memory_roundtrip() -> None:
    code = [
        I(mnemonic="addi", rd=4, rs1=0, imm=2),
        I(mnemonic="addi", rd=5, rs1=0, imm=3),
        R(mnemonic="add", rd=6, rs1=4, rs2=5),
        S(mnemonic="sw", rs2=6, base=0, off=64),
        I(mnemonic="lw", rd=7, rs1=0, imm=64),
        Halt(),
    ]
    rows: list[list[Signals]] = [
        [alu_imm_row(AluOp.ADD, ExtOp.SIGNED)],
        [alu_imm_row(AluOp.ADD, ExtOp.SIGNED)],
        [alu_row(AluOp.ADD)],
        [mem_addr_row(), store_row(MemSize.WORD)],
        [mem_addr_row(), load_row(MemSize.WORD)],
        [Signals()],
    ]
    dp = make_dp(*code)
    for program_rows in rows:
        dp.tick_fetch()
        for row in program_rows:
            dp.tick(row)
        boundary(dp)
    assert dp.registers.read(6) == 5
    assert dp.registers.read(7) == 5
    assert dp.ram.read(64, MemSize.WORD) == 5
    assert dp.pc == 6
    assert dp.pmio.output == []
