"""Спецификация и кодирование инструкций 32-битной RISC ISA.

Форматы R/I/S/B/J, опкоды и раскладки бит -- в docs/ISA.md.
"""

from dataclasses import dataclass

REGISTER_COUNT = 32
OPCODE_SHIFT = 26
WORD_MASK = 0xFFFFFFFF  # ширина машинного слова
DISP26_MASK = 0x03FFFFFF  # Disp:26 у jmp/jal и PC: знак от бита 25
INT32_MIN_WORD = 0x80000000
HALT_WORD = 0xFC000000

# Trap-коды -- таблица в docs/ISA.md, раздел Trap-коды.
# Коды 1, 2, 5, 6 поднимает сама модель (датапас и CU),
# остальные codegen командой trap;
# коды 0 и 11-65535 -- резерв
TRAP_DIV_ZERO = 1
TRAP_RAM = 2
TRAP_HEAP = 3
TRAP_BOUNDS = 4
TRAP_PORT = 5
TRAP_UNKNOWN_OPCODE = 6
TRAP_INPUT_INT = 7
TRAP_INPUT_STRING = 8
TRAP_NEGATIVE_POWER = 9
TRAP_NEGATIVE_ALLOC = 10

OPCODE: dict[str, int] = {
    # R-класс
    "add": 0,
    "sub": 1,
    "mul": 2,
    "div": 3,
    "mod": 4,
    "and": 5,
    "or": 6,
    "slt": 7,
    "seq": 8,
    # I-класс
    "addi": 16,
    "lui": 17,
    "ori": 18,
    "lw": 19,
    "lb": 20,
    "lbu": 21,
    "jr": 22,
    "in": 23,
    # S-класс
    "sw": 32,
    "sb": 33,
    "out": 34,
    # B/J/системный класс
    "beq": 48,
    "bne": 49,
    "jmp": 52,
    "jal": 53,
    "trap": 62,
    "halt": 63,
}

# Опкоды с Disp:26: расширение imm16 у них идёт от бита 25
JUMP_OPCODES = frozenset((OPCODE["jmp"], OPCODE["jal"]))

# Роли регистров и порты -- соглашение docs/ISA.md (разделы "Регистры", "Ввод-вывод")
ZERO_REGISTER = 0
RA_REGISTER = 1
SP_REGISTER = 2
FP_REGISTER = 3
RESULT_REGISTER = 4
ARG_REGISTERS = (4, 5, 6, 7)
HP_REGISTER = 8
INPUT_PORT = 0
OUTPUT_PORT = 1


class ISAError(Exception):
    """Ошибка кодирования инструкции ISA (регистр, immediate или смещение за диапазоном)."""


def _opcode(mnemonic: str, allowed: frozenset[str] | None = None) -> int:
    op = OPCODE.get(mnemonic)
    if op is None:
        raise ISAError(f"неизвестная мнемоника инструкции: {mnemonic}")
    if allowed is not None and mnemonic not in allowed:
        raise ISAError(f"мнемоника {mnemonic} не поддерживается этим форматом")
    return op


def _reg(value: int) -> int:
    if not 0 <= value < REGISTER_COUNT:
        raise ISAError(f"регистр R{value} выходит за диапазон R0..R{REGISTER_COUNT - 1}")
    return value


def signed(value: int, bits: int = 32) -> int:
    """Знаковое чтение сколько-то битного шаблона."""
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >= 1 << (bits - 1) else value


def sext(value: int, bits: int) -> int:
    """Знаковое расширение сколько-то битного значения до 32-битного шаблона."""
    return signed(value, bits) & WORD_MASK


def fits_imm16(value: int, unsigned: bool = False) -> bool:
    """Помещается ли значение в 16-битное поле imm."""
    below, above = (0, 0xFFFF) if unsigned else (-0x8000, 0x7FFF)
    return below <= value <= above


def _imm16(value: int, unsigned: bool = False) -> int:
    if not fits_imm16(value, unsigned):
        below, above = (0, 0xFFFF) if unsigned else (-0x8000, 0x7FFF)
        raise ISAError(f"imm16 выходит за диапазон [{below}; {above}]: {value}")
    return value & 0xFFFF


def _imm26(value: int) -> int:
    below, above = -(1 << 25), (1 << 25) - 1
    if not below <= value <= above:
        raise ISAError(f"disp26 выходит за диапазон [{below}; {above}]: {value}")
    return value & 0x3FFFFFF


@dataclass(frozen=True)
class R:
    mnemonic: str
    rd: int
    rs1: int
    rs2: int


@dataclass(frozen=True)
class I:
    mnemonic: str
    rd: int
    rs1: int
    imm: int


@dataclass(frozen=True)
class S:
    mnemonic: str
    rs2: int
    base: int
    off: int


@dataclass(frozen=True)
class B:
    mnemonic: str
    rs1: int
    rs2: int
    disp: int


@dataclass(frozen=True)
class J:
    mnemonic: str
    disp: int


@dataclass(frozen=True)
class Jr:
    rs: int


@dataclass(frozen=True)
class In:
    rd: int
    port: int


@dataclass(frozen=True)
class Out:
    rs: int
    port: int


@dataclass(frozen=True)
class Trap:
    code: int


@dataclass(frozen=True)
class Halt:
    pass


Instruction = R | I | S | B | J | Jr | In | Out | Trap | Halt


def encode(ins: Instruction) -> int:
    if isinstance(ins, int):
        raise ISAError("encode получает инструкцию, а не закодированное слово")
    if isinstance(ins, R):
        op = _opcode(ins.mnemonic, frozenset((
            "add", "sub", "mul", "div", "mod", "and", "or", "slt", "seq",
        )))
        return (
            (op << OPCODE_SHIFT)
            | (_reg(ins.rd) << 21)
            | (_reg(ins.rs1) << 16)
            | (_reg(ins.rs2) << 11)
        )
    if isinstance(ins, I):
        op = _opcode(ins.mnemonic, frozenset((
            "addi", "lui", "ori", "lw", "lb", "lbu",
        )))
        if ins.mnemonic == "lui" and ins.rs1 != 0:
            raise ISAError("lui требует нулевого Rs1")
        imm = _imm16(ins.imm, unsigned=ins.mnemonic in ("lui", "ori"))
        return (
            (op << OPCODE_SHIFT)
            | (_reg(ins.rd) << 21)
            | (_reg(ins.rs1) << 16)
            | imm
        )
    if isinstance(ins, S):
        op = _opcode(ins.mnemonic, frozenset(("sw", "sb")))
        off = _imm16(ins.off, unsigned=ins.mnemonic == "out")
        return (
            (op << OPCODE_SHIFT)
            | (_reg(ins.rs2) << 21)
            | (_reg(ins.base) << 16)
            | off
        )
    if isinstance(ins, B):
        op = _opcode(ins.mnemonic, frozenset(("beq", "bne")))
        return (
            (op << OPCODE_SHIFT)
            | (_reg(ins.rs1) << 21)
            | (_reg(ins.rs2) << 16)
            | _imm16(ins.disp)
        )
    if isinstance(ins, J):
        return (_opcode(ins.mnemonic, frozenset(("jmp", "jal"))) << OPCODE_SHIFT) | _imm26(ins.disp)
    if isinstance(ins, Jr):
        return (OPCODE["jr"] << OPCODE_SHIFT) | (_reg(ins.rs) << 16)
    if isinstance(ins, In):
        return (OPCODE["in"] << OPCODE_SHIFT) | (
            (_reg(ins.rd) << 21) | _imm16(ins.port, unsigned=True)
        )
    if isinstance(ins, Out):
        return (OPCODE["out"] << OPCODE_SHIFT) | (
            (_reg(ins.rs) << 21) | _imm16(ins.port, unsigned=True)
        )
    if isinstance(ins, Trap):
        return (OPCODE["trap"] << OPCODE_SHIFT) | _imm16(ins.code, unsigned=True)
    if type(ins) is Halt:  # не isinstance: чужой класс не должен молча стать halt
        return HALT_WORD
    raise ISAError(f"encode не знает инструкцию {type(ins).__name__}")


def mnemonic(ins: Instruction) -> str:
    if isinstance(ins, R):
        return f"{ins.mnemonic} R{ins.rd}, R{ins.rs1}, R{ins.rs2}"
    if isinstance(ins, I):
        if ins.mnemonic == "addi":
            return f"{ins.mnemonic} R{ins.rd}, R{ins.rs1}, {ins.imm}"
        if ins.mnemonic in ("lui", "ori"):
            return f"{ins.mnemonic} R{ins.rd}, {ins.imm}"
        return f"{ins.mnemonic} R{ins.rd}, {ins.imm}(R{ins.rs1})"
    if isinstance(ins, S):
        if ins.mnemonic in ("sw", "sb"):
            return f"{ins.mnemonic} R{ins.rs2}, {ins.off}(R{ins.base})"
        return f"{ins.mnemonic} R{ins.rs2}, {ins.off}"
    if isinstance(ins, B):
        return f"{ins.mnemonic} R{ins.rs1}, R{ins.rs2}, {ins.disp}"
    if isinstance(ins, J):
        return f"{ins.mnemonic} {ins.disp}"
    if isinstance(ins, Jr):
        return f"jr R{ins.rs}"
    if isinstance(ins, In):
        return f"in R{ins.rd}, {ins.port}"
    if isinstance(ins, Out):
        return f"out R{ins.rs}, {ins.port}"
    if isinstance(ins, Trap):
        return f"trap {ins.code}"
    return "halt"  # Halt


_OPCODE_NAMES: dict[int, str] = {code: name for name, code in OPCODE.items()}


def decode(word: int) -> Instruction:
    """Обратное к encode: машинное слово -> инструкция (дамп и журнал)."""
    name = _OPCODE_NAMES.get((word >> OPCODE_SHIFT) & 0x3F)
    if name is None:
        raise ISAError(f"неизвестный опкод в слове {word:08x}")
    if name == "jr":
        return Jr(rs=(word >> 16) & 0x1F)
    if name == "in":
        return In(rd=(word >> 21) & 0x1F, port=word & 0xFFFF)
    if name == "out":
        return Out(rs=(word >> 21) & 0x1F, port=word & 0xFFFF)
    if name in ("beq", "bne"):
        return B(
            mnemonic=name,
            rs1=(word >> 21) & 0x1F,
            rs2=(word >> 16) & 0x1F,
            disp=signed(word, 16),
        )
    if name in ("jmp", "jal"):
        return J(mnemonic=name, disp=signed(word, 26))
    if name == "trap":
        return Trap(code=word & 0xFFFF)
    if name == "halt":
        return Halt()
    if name in ("sw", "sb"):
        return S(
            mnemonic=name,
            rs2=(word >> 21) & 0x1F,
            base=(word >> 16) & 0x1F,
            off=signed(word, 16),
        )
    if name in ("addi", "lui", "ori", "lw", "lb", "lbu"):
        imm = word & 0xFFFF if name in ("lui", "ori") else signed(word, 16)
        return I(
            mnemonic=name,
            rd=(word >> 21) & 0x1F,
            rs1=(word >> 16) & 0x1F,
            imm=imm,
        )
    return R(
        mnemonic=name,
        rd=(word >> 21) & 0x1F,
        rs1=(word >> 16) & 0x1F,
        rs2=(word >> 11) & 0x1F,
    )


def word_mnemonic(word: int) -> str:
    """Мнемоника машинного слова для журнала; запасной опкод -- заглушка."""
    try:
        return mnemonic(decode(word))
    except ISAError:
        return f"слово 0x{word:08x} (неизвестный опкод)"


def listing_line(address: int, ins: Instruction, label: str | None = None) -> str:
    """Строка листинга; label заменяет смещение ветвления именем метки."""
    text = mnemonic(ins)
    if label is not None and isinstance(ins, B | J):
        text = " ".join([*text.split()[:-1], label])
    return f"{address} - {encode(ins):08x} - {text}"


def pack_bin(static: bytes, code: list[Instruction]) -> bytes:
    """
    Собирает загрузочный `.bin`.

    4 байта static_size, затем static_size байт образа
    статики, затем слова инструкций.
    """
    if len(static) % 4 != 0:
        raise ISAError(f"static_size не кратен 4: {len(static)}")
    out = bytearray(len(static).to_bytes(4, "little"))
    out += static
    for ins in code:
        out += encode(ins).to_bytes(4, "little")
    return bytes(out)


def unpack_bin(data: bytes) -> tuple[bytes, list[int]]:
    """Разбирает загрузочный `.bin` (формат -- в pack_bin).

    Возвращает (образ статики, слова кода); размер образа не проверяется --
    границы статики проверяет загрузчик машины.
    """
    if len(data) < 4:
        raise ValueError(".bin короче заголовка: нет static_size")
    static_size = int.from_bytes(data[:4], "little")
    if static_size % 4 != 0:
        raise ValueError(f"static_size не кратен 4: {static_size}")
    if len(data) < 4 + static_size:
        raise ValueError(".bin обрезан: статика меньше заявленного размера")
    static = bytes(data[4:4 + static_size])
    rest = data[4 + static_size:]
    if len(rest) % 4 != 0:
        raise ValueError("хвост .bin не кратен 4: слова кода битые")
    words = [int.from_bytes(rest[i:i + 4], "little") for i in range(0, len(rest), 4)]
    return static, words
