"""Дата-пас процессора

Компоненты повторяют схему docs/schemes/DataPath.svg, контракты сигналов -- в
docs/schemes.md (Data Path и "Сигналы управления от CU"). Модель тактируется
целиком: один вызов tick() -- один такт; комбинационная логика считается от
"старых" значений регистров, защёлкивание происходит в конце такта.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

from src.isa import (
    DISP26_MASK,
    INPUT_PORT,
    OUTPUT_PORT,
    RA_REGISTER,
    REGISTER_COUNT,
    TRAP_DIV_ZERO,
    TRAP_PORT,
    TRAP_RAM,
    WORD_MASK,
    sext,
    signed,
)
from src.machine.config import RAM_SIZE

PC_MASK = DISP26_MASK  # PC -- 26 бит: IMEM 256 МиБ, адресация в словах


class AluOp(Enum):
    """Операция ALU"""

    ADD = 0
    SUB = 1
    MUL = 2
    DIV = 3
    MOD = 4
    AND = 5
    OR = 6
    SLT = 7
    SEQ = 8


class ExtOp(Enum):
    """Режим расширения непосредственного поля в 32-битное значение."""

    SIGNED = 0  # знаковое расширение imm16
    ZERO = 1  # нулевое расширение imm16 (ori)
    HI = 2  # imm16 в старшую половину (lui)
    SIGNED26 = 3  # знаковое расширение Disp:26 (jmp/jal)


class PcSource(Enum):
    """ps_sel: источник нового PC."""

    INC = 0
    ALU = 1  # цель перехода
    REG = 2  # jr: регистр из поля 20-16


class LSource(Enum):
    """l_sel: левый операнд ALU."""

    REG_20_16 = 0
    REG_25_21 = 1
    INC = 2


class RSource(Enum):
    """r_sel: правый операнд ALU."""

    REG_15_11 = 0  # Rs2 у R-формата
    EXT = 1  # imm от Ext 16>32
    REG_20_16 = 2  # Rs2 у B-формата


class WrSource(Enum):
    """wr_sel: данные записи в регистровый файл."""

    DR = 0
    PMIO = 1  # in
    INC = 2  # link jal


class WrAddrSource(Enum):
    """wr_addr_sel: источник адреса записи в регистровый файл."""

    IR = 0  # поле 25-21
    RA = 1  # фиксированный R1


class MemTarget(Enum):
    """mem_target: целевой блок для сигналов чтения и записи памяти."""

    RAM = 0
    PMIO = 1


class DrSource(Enum):
    """dr_sel: источник на выходе MUX DR."""

    ALU = 0
    RAM = 1
    RF = 2  # регистр из поля 25-21: значение для записи в RAM (sw/sb)


class MemSize(Enum):
    """size: разрядность доступа к памяти и режим расширения при загрузке."""

    WORD = 0
    BYTE = 1  # байт без знака: lbu/sb
    SBYTE = 2  # байт со знаковым расширением: lb


@dataclass(frozen=True)
class Signals:
    """Микрослово: сигналы, идущие в дата-пас (таблица в docs/schemes.md).

    Значения по умолчанию совпадают с нулевым микрословом -- строкой NOP:
    add R0, R0, R0 без записи и без обращения к памяти.
    """

    ps_sel: PcSource = PcSource.INC
    l_sel: LSource = LSource.REG_20_16
    r_sel: RSource = RSource.REG_15_11
    alu_op: AluOp = AluOp.ADD
    ext_op: ExtOp = ExtOp.SIGNED
    wr_sel: WrSource = WrSource.DR
    wr_addr_sel: WrAddrSource = WrAddrSource.IR
    mem_target: MemTarget = MemTarget.RAM
    dr_sel: DrSource = DrSource.ALU
    rf_we: bool = False
    pc_we: bool = False
    ir_we: bool = False
    ar_we: bool = False
    mem_we: bool = False
    mem_re: bool = False
    size: MemSize = MemSize.WORD


def _divmod_word(op: AluOp, lhs: int, rhs: int) -> int:
    """Частное с округлением к нулю или остаток со знаком делимого (контракт ISA)."""
    a, b = signed(lhs), signed(rhs)
    q = abs(a) // abs(b)
    if (a < 0) != (b < 0):
        q = -q
    return (q if op is AluOp.DIV else a - q * b) & WORD_MASK


class Registers:
    """Регистровый файл: 32 слова; R0 -- константный ноль, запись в него игнорируется.

    read_bypassed -- байпас внутри RF: когда EX пишет регистр, ID в тот же
    такт читает новое значение (RAW в конвейере); на R0 не действует.
    В бесконвейерной машине каждая строка читает до записи -- использует read().
    """

    def __init__(self) -> None:
        self._regs: list[int] = [0] * REGISTER_COUNT

    def _check_addr(self, addr: int) -> None:
        if not 0 < addr < REGISTER_COUNT:
            raise ValueError(f"номер регистра вне диапазона 1..{REGISTER_COUNT - 1}: {addr}")

    def read(self, addr: int) -> int:
        if addr == 0:
            return 0
        self._check_addr(addr)
        return self._regs[addr]

    def read_bypassed(self, addr: int, write_addr: int, write_data: int, rf_we: bool) -> int:
        if rf_we and addr != 0 and addr == write_addr:
            return write_data & WORD_MASK
        return self.read(addr)

    def write(self, addr: int, value: int) -> None:
        if addr == 0:
            return
        self._check_addr(addr)
        self._regs[addr] = value & WORD_MASK

    @property
    def values(self) -> tuple[int, ...]:
        """Срез всех 32 регистров для дампа и журнала."""
        return tuple(self._regs)


class Alu:
    """АЛУ: любая операция за один такт (допущение задания)."""

    def execute(self, op: AluOp, lhs: int, rhs: int) -> tuple[int, bool, bool]:
        """Возвращает (результат, zero_flag, деление на ноль)."""
        lhs &= WORD_MASK
        rhs &= WORD_MASK
        if op is AluOp.ADD:
            result = (lhs + rhs) & WORD_MASK
        elif op is AluOp.SUB:
            result = (lhs - rhs) & WORD_MASK
        elif op is AluOp.MUL:
            result = (signed(lhs) * signed(rhs)) & WORD_MASK
        elif op is AluOp.DIV or op is AluOp.MOD:
            if rhs == 0:
                return 0, True, True
            result = _divmod_word(op, lhs, rhs)
        elif op is AluOp.AND:
            result = lhs & rhs
        elif op is AluOp.OR:
            result = lhs | rhs
        elif op is AluOp.SLT:
            result = 1 if signed(lhs) < signed(rhs) else 0
        else:
            result = 1 if lhs == rhs else 0
        return result, result == 0, False


class Ext:
    """Расширение непосредственного поля IR до 32 бит."""

    def convert(self, op: ExtOp, ir: int) -> int:
        if op is ExtOp.HI:
            return (ir & 0xFFFF) << 16
        if op is ExtOp.ZERO:
            return ir & 0xFFFF
        if op is ExtOp.SIGNED26:
            return sext(ir & DISP26_MASK, 26)
        return sext(ir, 16)


class Ext8to32:
    """Адаптер ширины на пути RAM -> тракт данных (Ext 8/32>32 на схеме).

    Слово проходит целиком, байт расширяется нулевым (lbu) или знаковым (lb) образом.
    Запись в RAM адаптера не требует: маску до слова/байта накладывает сама Ram.write.
    """

    @staticmethod
    def to_reg(size: MemSize, value: int) -> int:
        if size is MemSize.WORD:
            return value & WORD_MASK
        byte = value & 0xFF
        if size is MemSize.BYTE:
            return byte
        return sext(byte, 8)


class Ram:
    """Однопортовая память данных: байтовая адресация, слово -- 4 байта в little-endian.

    Доступ вне RAM или невыровненное слово игнорируется и помечается fault:
    DataPath переводит его в trap 2.
    """

    def __init__(self, size: int = RAM_SIZE) -> None:
        self._data = bytearray(size)
        self.fault = False

    def load(self, addr: int, data: bytes) -> None:
        """Загрузка статики из .bin; выход за RAM -- ошибка."""
        if addr < 0 or addr + len(data) > len(self._data):
            raise ValueError(f"образ статики не помещается в RAM: [{addr}..{addr + len(data)})")
        self._data[addr:addr + len(data)] = data

    def read(self, addr: int, size: MemSize) -> int:
        if not self._check(addr, size):
            return 0
        if size is MemSize.WORD:
            return int.from_bytes(self._data[addr:addr + 4], "little")
        return self._data[addr]

    def write(self, addr: int, value: int, size: MemSize) -> int:
        """Пишет слово или байт; возвращает записанное значение."""
        if not self._check(addr, size):
            return 0
        if size is MemSize.WORD:
            stored = value & WORD_MASK
            self._data[addr:addr + 4] = stored.to_bytes(4, "little")
        else:
            stored = value & 0xFF
            self._data[addr] = stored
        return stored

    def as_bytes(self) -> bytes:
        """Полный образ памяти: для сравнения состояний двух машин."""
        return bytes(self._data)

    def _check(self, addr: int, size: MemSize) -> bool:
        end = addr + (4 if size is MemSize.WORD else 1)
        self.fault = not (1
            and 0 <= addr
            and end <= len(self._data)
            and (size is not MemSize.WORD or addr % 4 == 0)
        )
        return not self.fault


class PMIO:
    """Портовый ввод-вывод:
        - порт 0 -- вход (in читает)
        - порт 1 -- выход (out пишет)
        - другие порты -- `trap 5`

    Чтение опустевшего входа не ошибка: input_exhausted=True, значение 0.
    Моделирование останавливает машинный цикл (требование stream).
    """

    def __init__(self, input_tokens: Iterable[int] = ()) -> None:
        # итератор, а не deque: источник может быть ленивым (stdin в терминале)
        self._input = iter(input_tokens)
        self.output: list[int] = []
        self.output_sink: Callable[[int], None] | None = None
        self.input_exhausted = False
        self.fault = False

    def read(self, port: int) -> int:
        self.fault = port != INPUT_PORT
        if self.fault:
            return 0
        try:
            return next(self._input) & 0xFF
        except StopIteration:
            self.input_exhausted = True
            return 0

    def write(self, port: int, value: int) -> None:
        self.fault = port != OUTPUT_PORT
        if not self.fault:
            token = value & 0xFF
            self.output.append(token)
            if self.output_sink is not None:
                self.output_sink(token)


class InstrMemory:
    """Память команд: 32-битные слова, адресация в словах от PC.

    Чтение вне памяти даёт нулевое слово; уход PC за пределы программы --
    ошибка программы, её ловит машинный цикл по границе памяти.
    """

    def __init__(self, words: Sequence[int] = ()) -> None:
        self._words = list(words)

    def load(self, words: Sequence[int]) -> None:
        self._words = list(words)

    def read(self, addr: int) -> int:
        if 0 <= addr < len(self._words):
            return self._words[addr]
        return 0

    def __len__(self) -> int:
        return len(self._words)


class DataPath:

    def __init__(self, imem_words: Sequence[int], input_tokens: Iterable[int] = ()) -> None:
        self.imem = InstrMemory(imem_words)
        self.ram = Ram()
        self.pmio = PMIO(input_tokens)
        self.registers = Registers()
        self.alu = Alu()
        self.ext = Ext()
        self.ext8to32 = Ext8to32()
        self.pc = 0
        self.ir = 0
        self.ar = 0
        self.zero_flag = False
        self.trap_code: int | None = None
        # Учёт для границы команды; это не сигнал CU.
        self._pc_written_in_instruction = False
        # журнал обращений к RAM/PMIO: заполняет tick(), чистит машинный цикл
        self.trace: list[str] = []

    @property
    def opcode(self) -> int:
        return (self.ir >> 26) & 0x3F

    @property
    def _rd_field(self) -> int:
        """Поле 25-21: Rd у R/I, Rs2 у S, Rs у out."""
        return (self.ir >> 21) & 0x1F

    @property
    def _rs1_field(self) -> int:
        """Поле 20-16: Rs1/Base, Rs у jr."""
        return (self.ir >> 16) & 0x1F

    @property
    def _rs2_field(self) -> int:
        """Поле 15-11: Rs2 у R/B."""
        return (self.ir >> 11) & 0x1F

    @property
    def _port(self) -> int:
        """Поле 15-0: номер порта у in/out."""
        return self.ir & 0xFFFF

    def tick_fetch(self, s: Signals = Signals(ir_we=True)) -> None:
        """Фаза fetch: защёлкивает IMEM[PC] только при ir_we."""
        self.trap_code = None
        if s.ir_we:
            self.ir = self.imem.read(self.pc)

    def tick(self, s: Signals) -> None:
        """Один такт на микрокоманду."""
        if s.mem_we and s.mem_re:
            raise ValueError("RAM однопортовая: mem_we и mem_re несовместимы в одном такте")
        self.trap_code = None

        reg_20_16 = self.registers.read(self._rs1_field)
        reg_15_11 = self.registers.read(self._rs2_field)
        reg_25_21 = self.registers.read(self._rd_field)
        inc = (self.pc + 1) & PC_MASK

        if s.l_sel is LSource.INC:
            l_val = inc
        elif s.l_sel is LSource.REG_25_21:
            l_val = reg_25_21
        else:
            l_val = reg_20_16
        if s.r_sel is RSource.EXT:
            r_val = self.ext.convert(s.ext_op, self.ir)
        elif s.r_sel is RSource.REG_20_16:
            r_val = reg_20_16
        else:
            r_val = reg_15_11

        alu_out, self.zero_flag, div_zero = self.alu.execute(s.alu_op, l_val, r_val)
        if div_zero:
            self._trap(TRAP_DIV_ZERO)

        mem_val = 0
        pmio_val = 0
        if s.mem_re:
            if s.mem_target is MemTarget.PMIO:
                pmio_val = self.pmio.read(self._port)
                self._trap_if(self.pmio.fault, TRAP_PORT)
                if self.pmio.fault:
                    self.trace.append(f"PMIO[{self._port}] порт недоступен")
                elif self.pmio.input_exhausted:
                    self.trace.append(f"PMIO[{INPUT_PORT}] вход исчерпан")
                else:
                    self.trace.append(f"PMIO[{INPUT_PORT}] -> 0x{pmio_val:02x}")
            else:
                raw = self.ram.read(self.ar, s.size)
                mem_val = self.ext8to32.to_reg(s.size, raw)
                self._trap_if(self.ram.fault, TRAP_RAM)
                if self.ram.fault:
                    self.trace.append(f"RAM[{self.ar}] чтение мимо памяти")
                else:
                    self._trace_mem("->", raw, s.size)

        if s.dr_sel is DrSource.ALU:
            dr_out = alu_out
        elif s.dr_sel is DrSource.RAM:
            dr_out = mem_val
        else:
            dr_out = reg_25_21
        if s.wr_sel is WrSource.DR:
            wr_data = dr_out
        elif s.wr_sel is WrSource.PMIO:
            wr_data = pmio_val
        else:
            wr_data = inc

        wr_addr = (
            RA_REGISTER
            if s.wr_addr_sel is WrAddrSource.RA
            else self._rd_field
        )

        if s.mem_we:
            if s.mem_target is MemTarget.PMIO:
                self.pmio.write(self._port, reg_25_21)
                self._trap_if(self.pmio.fault, TRAP_PORT)
                if self.pmio.fault:
                    self.trace.append(f"PMIO[{self._port}] порт недоступен")
                else:
                    self.trace.append(f"PMIO[{OUTPUT_PORT}] <- 0x{reg_25_21 & 0xFF:02x}")
            else:
                stored = self.ram.write(self.ar, dr_out, s.size)
                self._trap_if(self.ram.fault, TRAP_RAM)
                if self.ram.fault:
                    self.trace.append(f"RAM[{self.ar}] запись мимо памяти")
                else:
                    self._trace_mem("<-", stored, s.size)

        if s.ps_sel is PcSource.INC:
            pc_next = inc
        elif s.ps_sel is PcSource.ALU:
            pc_next = alu_out & PC_MASK
        else:
            pc_next = reg_20_16 & PC_MASK
        # trap в такте подавляет коммит архитектурного состояния:
        # PC, AR и регистры не защёлкиваются; память при fault игнорирует
        # обращение сама, поэтому mem-записи вне commit -- но ir_we под ним:
        # IR остаётся на команде, дамп её покажет
        commit = self.trap_code is None
        if commit:
            if s.ir_we:
                self.ir = self.imem.read(self.pc)
            if s.pc_we:
                self.pc = pc_next
                self._pc_written_in_instruction = True
            if s.ar_we:
                self.ar = alu_out
            if s.rf_we:
                self.registers.write(wr_addr, wr_data)

    def end_instruction(self) -> None:
        """Завершает команду; PC увеличивается, если команда не меняла его сама."""
        if not self._pc_written_in_instruction:
            self.pc = (self.pc + 1) & PC_MASK
        self._pc_written_in_instruction = False

    def _trace_mem(self, arrow: str, value: int, size: MemSize) -> None:
        hex_value = f"0x{value:08x}" if size is MemSize.WORD else f"0x{value:02x}"
        self.trace.append(f"RAM[{self.ar}] {arrow} {hex_value}")

    def raise_trap(self, code: int) -> None:
        """Принудительный trap: системная команда trap (код -- поле 15-0 IR)
        и неизвестный опкод; машинный цикл останавливает прогон по trap_code."""
        self._trap(code)

    def _trap(self, code: int) -> None:
        if self.trap_code is None:
            self.trap_code = code

    def _trap_if(self, condition: bool, code: int) -> None:
        if condition:
            self._trap(code)
