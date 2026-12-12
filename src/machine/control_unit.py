"""Control Unit

Микрослова -- сигналы датапаса (Signals) + transition (next / jz / dispatch).
ROM один для обеих машин (без конвейера и конвейер).
Машинный цикл после fetch вызывает start() -- Dispatch по опкоду IR;
CU гонит микропрограмму тактами tick() до строки с transition = dispatch,
затем цикл делает границу команд (PC <- PC+1) и снова fetch.

Семантика переходов MUX mPC:
- next -- следующая строка (mPC + 1);
- jz -- если zero_flag, на строку jz_addr, иначе на mPC + 1;
флаг читается свежий -- он посчитан ALU в этом же такте (строка сравнения);
- dispatch -- микропрограмма закончена: mPC уходит в состояние ожидания,
реальный адрес даст Dispatch после fetch следующей команды.

Trap logic:
trap из датапаса обрывает микропрограмму -- оставшиеся строки не исполняются,
машинный цикл останавливает прогон по trap_code.
Системная команда trap поднимает trap с кодом из поля 15-0 IR;
неизвестный опкод на Dispatch -- trap 6 (docs/ISA.md, таблица trap-кодов).
"""

from dataclasses import dataclass
from enum import Enum

from src.isa import OPCODE, TRAP_UNKNOWN_OPCODE
from src.machine.datapath import (
    AluOp,
    DataPath,
    DrSource,
    ExtOp,
    LSource,
    MemSize,
    MemTarget,
    PcSource,
    RaSource,
    RbSource,
    RSource,
    Signals,
    WrAddrSource,
    WrSource,
)

_DISPATCH_PENDING = -1  # mPC ждёт Dispatch: машинный цикл делает fetch и start()


class Transition(Enum):
    """Переход MUX mPC; нумерация с нуля -- под будущее микрослово."""

    NEXT = 0
    JZ = 1
    DISPATCH = 2


@dataclass(frozen=True)
class MicroWord:
    """Ячейка Microcode ROM: сигналы датапаса + переход.

    По умолчанию NOP-строка `add R0, R0, R0`.
    """

    signals: Signals = Signals()
    transition: Transition = Transition.NEXT
    jz_addr: int | None = None

    def __post_init__(self) -> None:
        if self.transition is Transition.JZ and self.jz_addr is None:
            raise ValueError("jz-строка без адреса перехода")


class ControlUnit:
    """Микропрограммный автомат: ROM + mPC + MUX mPC + Trap logic."""

    def __init__(self) -> None:
        self._rom: list[MicroWord] = []
        self._dispatch: dict[int, int] = {}
        self._nop_addr = 0
        self._trap_addr = -1
        self._mpc = _DISPATCH_PENDING
        self._build_rom()

    @property
    def mpc(self) -> int:
        """Адрес текущей строки ROM; _DISPATCH_PENDING -- ждёт Dispatch."""
        return self._mpc

    @property
    def nop_addr(self) -> int:
        """Адрес строки NOP (skip у ветвлений, force у redirect в конвейере)."""
        return self._nop_addr

    @property
    def awaiting_dispatch(self) -> bool:
        """mPC ждёт Dispatch: микропрограмма закончена или оборвана trap."""
        return self._mpc == _DISPATCH_PENDING

    @property
    def redirect(self) -> bool:
        """Импульс: текущая строка перезаписывает PC (взятый переход).

        Выход в hazard конвейера: flush IF/ID и ID/EX + force NOP-строки.
        """
        if self._mpc == _DISPATCH_PENDING:
            return False
        signals = self._rom[self._mpc].signals
        return signals.pc_we and signals.ps_sel is not PcSource.INC

    def word(self, addr: int) -> MicroWord:
        """Ячейка ROM по адресу (для тестов и конвейера)."""
        if not 0 <= addr < len(self._rom):
            raise ValueError(f"адрес вне ROM: {addr}")
        return self._rom[addr]

    def force_nop(self) -> None:
        """force NOP-строки в mPC -- механизм redirect в конвейере."""
        self._mpc = self._nop_addr

    @property
    def busy(self) -> bool:
        """CU занят микропрограммой (transition != dispatch) -> вход hazard."""
        return self._mpc != _DISPATCH_PENDING and (
            self._rom[self._mpc].transition is not Transition.DISPATCH
        )

    def start(self, dp: DataPath) -> None:
        """Dispatch: опкод IR -> стартовая строка микропрограммы (после fetch)."""
        if dp.opcode not in self._dispatch:
            dp.raise_trap(TRAP_UNKNOWN_OPCODE)
            self._mpc = _DISPATCH_PENDING
            return
        self._mpc = self._dispatch[dp.opcode]

    def tick(self, dp: DataPath) -> None:
        if self._mpc == _DISPATCH_PENDING:
            raise ValueError("CU ждёт Dispatch: выполните start() после fetch")
        word = self._rom[self._mpc]
        dp.tick(word.signals)
        # Trap logic: код системной trap -- поле 15-0 IR; поднимаем только
        # на строке trap -- форс-NOP такт со смытым IR не поднимет ложный trap
        if self._mpc == self._trap_addr and dp.opcode == OPCODE["trap"]:
            dp.raise_trap(dp.ir & 0xFFFF)
        self._mpc = self._next_mpc(word, dp)

    def _next_mpc(self, word: MicroWord, dp: DataPath) -> int:
        if dp.trap_code is not None or word.transition is Transition.DISPATCH:
            return _DISPATCH_PENDING
        if word.transition is Transition.JZ and dp.zero_flag and word.jz_addr is not None:
            return word.jz_addr
        return self._mpc + 1

    def _build_rom(self) -> None:
        def program(opcode: int, *rows: MicroWord) -> None:
            start = len(self._rom)
            self._dispatch[opcode] = start
            self._rom.extend(rows)

        def row(signals: Signals, transition: Transition = Transition.DISPATCH) -> MicroWord:
            return MicroWord(signals=signals, transition=transition)

        # R-арифметика: L = регистр 20-16, R = регистр 15-11; у каждой
        # операции своя строка: alu_op декодируется из опкода на Dispatch.
        # Нулевое слово -- это add, его строка обязана быть первой в ROM
        for name, op in (
            ("add", AluOp.ADD),
            ("sub", AluOp.SUB),
            ("mul", AluOp.MUL),
            ("div", AluOp.DIV),
            ("mod", AluOp.MOD),
            ("and", AluOp.AND),
            ("or", AluOp.OR),
            ("slt", AluOp.SLT),
            ("seq", AluOp.SEQ),
        ):
            program(OPCODE[name], row(Signals(alu_op=op, rf_we=True)))

        # I-арифметика: операнд -- imm от Ext; у каждой операции своя строка
        for name, op, ext in (
            ("addi", AluOp.ADD, ExtOp.SIGNED),
            ("lui", AluOp.ADD, ExtOp.HI),
            ("ori", AluOp.OR, ExtOp.ZERO),
        ):
            program(OPCODE[name], row(Signals(
                alu_op=op, ext_op=ext, r_sel=RSource.EXT, rf_we=True,
            )))

        # Память: строка 1 -- Base + Off через ALU в AR, строка 2 -- доступ
        def mem_addr() -> MicroWord:
            return row(Signals(r_sel=RSource.EXT, ar_we=True), Transition.NEXT)

        for name, size in (
            ("lw", MemSize.WORD),
            ("lb", MemSize.SBYTE),
            ("lbu", MemSize.BYTE),
        ):
            program(OPCODE[name], mem_addr(), row(Signals(
                mem_re=True,
                mem_target=MemTarget.RAM,
                dr_sel=DrSource.RAM,
                rf_we=True,
                size=size,
            )))
        for name, size in (
            ("sw", MemSize.WORD),
            ("sb", MemSize.BYTE),
        ):
            program(OPCODE[name], mem_addr(), row(Signals(
                mem_we=True,
                mem_target=MemTarget.RAM,
                dr_sel=DrSource.REG_A,
                r_a_sel=RaSource.REG_25_21,
                size=size,
            )))

        # Общая skip-строка: not-taken у ветвлений попадает сюда и уходит на
        # dispatch без записи в датапас
        self._nop_addr = len(self._rom)
        self._rom.append(MicroWord(transition=Transition.DISPATCH))
        skip_addr = self._nop_addr

        def compare(op: AluOp) -> MicroWord:
            # B-формат: Rs1 в поле 25-21 (порт A), Rs2 в поле 20-16 (порт B);
            # beq сравнивает через SEQ: zero_flag = "не равно", поэтому и там,
            # и там jz ведёт на skip-строку (not-taken), а провал -- на строку перехода
            return MicroWord(
                signals=Signals(
                    r_a_sel=RaSource.REG_25_21, r_b_sel=RbSource.REG_20_16, alu_op=op,
                ),
                transition=Transition.JZ,
                jz_addr=skip_addr,
            )

        program(OPCODE["beq"], compare(AluOp.SEQ), row(self._branch_signals()))
        program(OPCODE["bne"], compare(AluOp.SUB), row(self._branch_signals()))

        program(OPCODE["jmp"], row(self._branch_signals(ExtOp.SIGNED26)))

        program(OPCODE["jal"], row(Signals(
            l_sel=LSource.INC,
            r_sel=RSource.EXT,
            alu_op=AluOp.ADD,
            ext_op=ExtOp.SIGNED26,
            ps_sel=PcSource.ALU,
            pc_we=True,
            rf_we=True,
            wr_sel=WrSource.INC,
            wr_addr_sel=WrAddrSource.RA,
        )))

        program(OPCODE["jr"], row(Signals(ps_sel=PcSource.REG, pc_we=True)))
        program(OPCODE["in"], row(Signals(
            mem_re=True,
            mem_target=MemTarget.PMIO,
            rf_we=True,
            wr_sel=WrSource.PMIO,
        )))
        program(OPCODE["out"], row(Signals(
            mem_we=True,
            mem_target=MemTarget.PMIO,
            r_a_sel=RaSource.REG_25_21,
        )))
        program(OPCODE["trap"], row(Signals()))  # код поднимет Trap logic
        program(OPCODE["halt"], row(Signals()))
        self._trap_addr = self._dispatch[OPCODE["trap"]]

    @staticmethod
    def _branch_signals(ext_op: ExtOp = ExtOp.SIGNED) -> Signals:
        """Цель перехода: PC+1 + Disp -> PC."""
        return Signals(
            l_sel=LSource.INC,
            r_sel=RSource.EXT,
            alu_op=AluOp.ADD,
            ext_op=ext_op,
            ps_sel=PcSource.ALU,
            pc_we=True,
        )
