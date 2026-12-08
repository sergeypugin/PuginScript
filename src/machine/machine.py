"""Машина без конвейера: машинный цикл поверх ControlUnit и DataPath.

Машинный цикл одной команды:
fetch (IR защёлкивается, PC не меняется) ->
-> Dispatch по опкоду IR ->
-> микропрограмма тактами CU ->
-> граница команд
(PC <- PC+1, если микропрограмма не писала PC сама).

Причины остановки:
- halt (код завершения -- R4)
- trap (код причины -- в датапасе)
- исчерпание входного буфера PMIO (не trap, требование stream)
- PC вне программы
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

from src.isa import (
    OPCODE,
    REGISTER_COUNT,
    RESULT_REGISTER,
    SP_REGISTER,
    unpack_bin,
    word_mnemonic,
)
from src.machine.config import RAM_SIZE
from src.machine.control_unit import ControlUnit
from src.machine.datapath import DataPath, Signals


class StopKind(Enum):
    """Причина останова машинного цикла."""

    HALT = "halt"
    TRAP = "trap"
    INPUT_EXHAUSTED = "input exhausted"
    PC_OUT_OF_PROGRAM = "pc out of program"


@dataclass(frozen=True)
class JournalEntry:
    """Строка журнала: команда из IMEM и эффекты."""

    pc: int
    mnemonic: str
    ticks: int  # у Machine -- полный цикл с fetch, у конвейера -- такты EX
    registers: tuple[int, ...]  # состояние RF после команды
    ops: tuple[str, ...]  # обращения к RAM и PMIO в порядке следования


def journal_entry(
    dp: DataPath, pc: int, word: int, ticks: int, ops: tuple[str, ...],
) -> JournalEntry:
    """Строка журнала из состояния датапаса на границе команды."""
    return JournalEntry(
        pc=pc,
        mnemonic=word_mnemonic(word),
        ticks=ticks,
        registers=dp.registers.values,
        ops=ops,
    )


def stop_text(
    stop_kind: StopKind | None, trap_code: int | None, exit_code: int, paused: bool = False,
) -> str:
    """Причина останова человеком читаемым текстом; paused -- лимит тактов CLI."""
    if stop_kind is None:
        return "пауза по лимиту тактов" if paused else "работает"
    if stop_kind is StopKind.HALT:
        return f"halt (код завершения R4 = {exit_code})"
    if stop_kind is StopKind.TRAP:
        return f"trap {trap_code}"
    if stop_kind is StopKind.INPUT_EXHAUSTED:
        return "входной буфер исчерпан"
    return "PC вне программы"


def format_dump(pc: int, ticks: int, stop: str, registers: tuple[int, ...]) -> str:
    """Дамп состояния: PC, такты, причина останова, все 32 регистра."""
    lines = [
        f"PC      = {pc:#010x}",
        f"такты   = {ticks}",
        f"останов = {stop}",
    ]
    for row in range(0, REGISTER_COUNT, 4):
        lines.append(" ".join(
            f"R{i:<2}={registers[i]:#010x}" for i in range(row, row + 4)
        ))
    return "\n".join(lines)


class Machine:
    """Связка CU + DataPath: машинный цикл, журнал работы, дамп."""

    def __init__(
        self,
        code: Sequence[int],
        static: bytes = b"",
        input_tokens: Iterable[int] = (),
    ) -> None:
        if len(static) > RAM_SIZE:
            raise ValueError(f"статика не помещается в RAM: {len(static)} > {RAM_SIZE}")
        self.dp = DataPath(code, input_tokens)
        self.dp.ram.load(0, static)
        self.dp.registers.write(SP_REGISTER, RAM_SIZE)
        self.cu = ControlUnit()
        self.ticks = 0
        self.journal: list[JournalEntry] = []
        self.stop_kind: StopKind | None = None
        self.trap_code: int | None = None
        self._in_flight: int | None = None  # адрес команды между fetch и dispatch
        self._instr_start = 0  # такт, с которого началась текущая команда

    @classmethod
    def from_bin(cls, data: bytes, input_tokens: Iterable[int] = ()) -> Machine:
        """Загрузка образа .bin: статика в RAM, слова кода в IMEM."""
        static, code = unpack_bin(data)
        return cls(code, static, input_tokens)

    @property
    def stopped(self) -> bool:
        return self.stop_kind is not None

    @property
    def exit_code(self) -> int:
        """Код завершения halt -- R4 (docs/ISA.md, Управление)."""
        return self.dp.registers.read(RESULT_REGISTER)

    @property
    def output(self) -> bytes:
        """Байты, выведенные программой в выходной порт PMIO."""
        return bytes(self.dp.pmio.output)

    def run(self) -> None:
        """Прогон до останова: halt, trap, исчерпание входа, PC вне программы."""
        while self.stop_kind is None:
            self.step()

    def step(self) -> None:
        """Один машинный цикл

        После останова вызывает RuntimeError.
        """
        if self._in_flight is None:
            self.micro_step()  # такт fetch
        while self.stop_kind is None and self._in_flight is not None:
            self.micro_step()  # строки микропрограммы до конца команды

    def micro_step(self) -> None:
        """Один такт: fetch или одна строка микропрограммы.

        После останова вызывает RuntimeError.
        """
        if self.stop_kind is not None:
            raise RuntimeError("машина остановлена: шаг невозможен")
        dp, cu = self.dp, self.cu
        if self._in_flight is None:
            if not 0 <= dp.pc < len(dp.imem):
                self.stop_kind = StopKind.PC_OUT_OF_PROGRAM
                return
            dp.trace.clear()
            dp.tick_fetch(Signals(ir_we=True))
            self._in_flight = dp.pc
            self._instr_start = self.ticks
            self.ticks += 1
            cu.start(dp)
            if dp.trap_code is not None:
                self._finish_instruction()  # Dispatch отверг слово
            return
        cu.tick(dp)
        self.ticks += 1
        if cu.awaiting_dispatch:  # финальная строка или обрыв trap
            self._finish_instruction()

    def _finish_instruction(self) -> None:
        dp = self.dp
        instr_pc = self._in_flight
        self._in_flight = None
        assert instr_pc is not None
        self._journal(instr_pc, self.ticks - self._instr_start)
        if dp.trap_code is not None:
            self.stop_kind = StopKind.TRAP
            self.trap_code = dp.trap_code
            return
        dp.end_instruction()
        if dp.pmio.input_exhausted:
            self.stop_kind = StopKind.INPUT_EXHAUSTED
        elif dp.opcode == OPCODE["halt"]:
            self.stop_kind = StopKind.HALT

    def dump(self, paused: bool = False) -> str:
        """Дамп состояния: PC, такты, причина останова, все 32 регистра.

        Для паузы внутри команды (micro_step) добавляется строка
        с адресом незавершённой команды; paused -- останов по лимиту тактов.
        """
        text = format_dump(
            self.dp.pc,
            self.ticks,
            stop_text(self.stop_kind, self.trap_code, self.exit_code, paused),
            self.dp.registers.values,
        )
        if self._in_flight is not None:
            text += f"\nкоманда = {self._in_flight} (исполняется)"
        return text

    def _journal(self, pc: int, ticks: int) -> None:
        dp = self.dp
        self.journal.append(journal_entry(dp, pc, dp.ir, ticks, tuple(dp.trace)))
