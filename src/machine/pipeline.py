"""Конвейер IF/ID/EX на ControlUnit и DataPath.

Стадии:
- IF -- выборка по кольцу PC
- ID -- удержание слова между выборкой и EX: IF/ID перекачивается в ID/EX
- EX -- микропрограмма команды: Dispatch, чтение RF и Ext, ALU,
    память и запись RF (MEM и WB внутри EX)

ID не декодирует и не читает регистры -- это чистый слот задержки:
слово просто ждёт своего такта в EX (включая пузыри заполнения
и смытые ветки). ID/EX хранит слово команды (уйдёт в IR) и её адрес
(архитектурный PC для границы команды, журнала и распознавания
выхода за программу) -- всё, что EX потребляет на Dispatch.

Слова без адреса (pc = None) в журнал не попадают.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import NamedTuple

from src.isa import OPCODE, RESULT_REGISTER, SP_REGISTER, unpack_bin
from src.machine.config import RAM_SIZE
from src.machine.control_unit import ControlUnit
from src.machine.datapath import PC_MASK, DataPath
from src.machine.machine import (
    JournalEntry,
    StopKind,
    format_dump,
    journal_entry,
    stop_text,
)


@dataclass(frozen=True)
class _Latch:
    """Содержимое IF/ID или ID/EX: слово команды и её адрес.

    pc = None -- пузырь (заполнение, смытая ветка): слово гонится
    по микропрограмме, но командой не является.
    """

    instr: int
    pc: int | None


_NOP = _Latch(0, None)  # пузырь: нулевое слово -- безвредный add без адреса


class Retired(NamedTuple):
    """Команда, закончившая микропрограмму в EX на этом такте."""

    pc: int
    word: int
    ticks: int  # тактов конвейера заняла микропрограмма команды
    ops: tuple[str, ...]


class Pipeline:
    """Конвейер: кольцо PC + защёлки IF/ID, ID/EX + EX на базе CU и DataPath."""

    def __init__(self, code: Sequence[int], input_tokens: Iterable[int] = ()) -> None:
        self.dp = DataPath(code, input_tokens)
        self.cu = ControlUnit()
        self.pc = 0  # кольцо выборки (PC схемы)
        self.if_id = _NOP
        self.id_ex = _NOP
        self.retired: tuple[Retired, ...] = ()
        self.halt_retired = False
        self.pc_out = False
        self._ex: _Latch | None = None  # команда, которая сейчас исполняется в EX
        self._ex_ticks = 0

    @property
    def in_flight_pc(self) -> int | None:
        """Адрес команды в стадии EX; None -- EX пуст или занят пузырём."""
        return self._ex.pc if self._ex is not None and self._ex.pc is not None else None

    def tick(self) -> None:
        """Один такт конвейера: EX, затем защёлки, затем dispatch."""
        dp, cu = self.dp, self.cu
        busy = cu.busy
        redirect = cu.redirect
        # инвариант ROM: redirect-строка всегда финальная (transition = dispatch)
        assert not (busy and redirect)
        idle = cu.awaiting_dispatch

        # EX: такт микропрограммы; столл его не морозит
        retired: list[Retired] = []
        if not idle:
            cu.tick(dp)
            if self._ex is not None:
                self._ex_ticks += 1
                if cu.awaiting_dispatch:
                    if self._ex.pc is not None:
                        retired.append(Retired(
                            self._ex.pc, self._ex.instr, self._ex_ticks, tuple(dp.trace),
                        ))
                        if dp.opcode == OPCODE["halt"]:
                            self.halt_retired = True
                        if dp.trap_code is None and self._ex.pc < len(dp.imem):
                            dp.end_instruction()
                    self._ex = None

        # защёлки и кольцо: stall морозит, redirect чистит, иначе сдвиг
        if busy:
            pass
        elif redirect:
            self.pc = dp.pc  # цель перехода защёлкнута dp.tick в этот же такт
            self.if_id = _NOP
            self.id_ex = _NOP
        else:
            self.id_ex = self.if_id
            self.if_id = _Latch(dp.imem.read(self.pc), self.pc)
            self.pc = (self.pc + 1) & PC_MASK

        # Dispatch: слово из ID/EX начинает исполняться в EX, опкод
        # выбирает первую строку микропрограммы. Если на этом такте
        # зафиксирован останов (trap, halt, исчерпание входа), следующая
        # команда не запускается: она не исполняется и не попадает
        # в журнал -- ровно так же останавливается машина без конвейера.
        # На такте redirect вместо dispatch исполняется NOP-строка:
        # команда смытой ветки не должна начинаться
        terminal = dp.trap_code is not None or dp.pmio.input_exhausted or self.halt_retired
        if terminal:
            pass
        elif redirect:
            cu.force_nop()
        elif cu.awaiting_dispatch:
            dp.trace.clear()
            dp.ir = self.id_ex.instr
            if self.id_ex.pc is not None:
                dp.pc = self.id_ex.pc
            cu.start(dp)
            if cu.awaiting_dispatch:
                # Dispatch отверг слово (неизвестный опкод):
                # команда уходит в журнал сразу, в EX она не попадёт.
                assert self.id_ex.pc is not None
                retired.append(Retired(self.id_ex.pc, self.id_ex.instr, 0, ()))
            elif self.id_ex.pc is not None and self.id_ex.pc >= len(dp.imem):
                self.pc_out = True  # слово за пределами программы в EX не попадает
            else:
                self._ex = self.id_ex
                self._ex_ticks = 0
        self.retired = tuple(retired)


class PipelineMachine:
    """Конвейерная машина: прогон, остановы, журнал, дамп (зеркало Machine)."""

    def __init__(
        self,
        code: Sequence[int],
        static: bytes = b"",
        input_tokens: Iterable[int] = (),
    ) -> None:
        if len(static) > RAM_SIZE:
            raise ValueError(f"статика не помещается в RAM: {len(static)} > {RAM_SIZE}")
        self.pipeline = Pipeline(code, input_tokens)
        self.pipeline.dp.ram.load(0, static)
        self.pipeline.dp.registers.write(SP_REGISTER, RAM_SIZE)
        self.ticks = 0
        self.journal: list[JournalEntry] = []
        self.stop_kind: StopKind | None = None
        self.trap_code: int | None = None

    @classmethod
    def from_bin(cls, data: bytes, input_tokens: Iterable[int] = ()) -> PipelineMachine:
        """Загрузка образа .bin: статика в RAM, слова кода в IMEM."""
        static, code = unpack_bin(data)
        return cls(code, static, input_tokens)

    @property
    def dp(self) -> DataPath:
        return self.pipeline.dp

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
        """Один такт конвейера; после останова вызывает RuntimeError."""
        if self.stop_kind is not None:
            raise RuntimeError("машина остановлена: шаг невозможен")
        if self.ticks == 0 and len(self.dp.imem) == 0:
            # пустая программа: машине без конвейера не нужен такт на заполнение
            self.stop_kind = StopKind.PC_OUT_OF_PROGRAM
            return
        self.pipeline.tick()
        self.ticks += 1
        for retired in self.pipeline.retired:
            self.journal.append(journal_entry(
                self.dp, retired.pc, retired.word, retired.ticks, retired.ops,
            ))
        dp = self.dp
        if dp.trap_code is not None:
            self.stop_kind = StopKind.TRAP
            self.trap_code = dp.trap_code
        elif dp.pmio.input_exhausted:
            self.stop_kind = StopKind.INPUT_EXHAUSTED
        elif self.pipeline.halt_retired:
            self.stop_kind = StopKind.HALT
        elif self.pipeline.pc_out:
            self.stop_kind = StopKind.PC_OUT_OF_PROGRAM

    def dump(self, paused: bool = False) -> str:
        """Дамп: архитектурный PC (стадия EX), такты, причина, регистры.

        На паузе внутри команды добавляется строка с её адресом --
        как у машины без конвейера.
        """
        text = format_dump(
            self.dp.pc,
            self.ticks,
            stop_text(self.stop_kind, self.trap_code, self.exit_code, paused),
            self.dp.registers.values,
        )
        in_flight = self.pipeline.in_flight_pc
        if in_flight is not None:
            text += f"\nкоманда = {in_flight} (исполняется)"
        return text
