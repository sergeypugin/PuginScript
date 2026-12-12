"""Потоковый обмен машины с терминалом: ленивый ввод и вывод по мере out.

Байтовая запись в консоль Windows не работает: консольный слой (PEP 528)
декодирует буфер как UTF-8 и блокируется навечно на неполной последовательности,
поэтому на Windows байты машины прогоняются через инкрементальный декодер и
пишутся текстом. На unix терминал принимает сырые байты -- там они идут
в исходном виде, без перекодирования.
"""

import codecs
import sys
from collections.abc import Iterator


def console_input() -> Iterator[int]:
    """Ленивое чтение stdin по байту: машина вводит байт в момент команды in."""
    while True:
        chunk = sys.stdin.buffer.read(1)
        if not chunk:
            return
        yield chunk[0]


class ConsoleSink:
    """Потоковый вывод байтов машины в консоль терминала.

    decode_utf8=None выбирает режим по платформе; явный аргумент -- для тестов.
    """

    def __init__(self, decode_utf8: bool | None = None) -> None:
        self._decoder: codecs.IncrementalDecoder | None = (
            codecs.getincrementaldecoder("utf-8")(errors="replace")
            if (sys.platform == "win32" if decode_utf8 is None else decode_utf8)
            else None
        )

    def write(self, value: int) -> None:
        if self._decoder is None:
            sys.stdout.buffer.write(bytes((value,)))
            sys.stdout.buffer.flush()
            return
        self._emit(self._decoder.decode(bytes((value,))))

    def flush(self) -> None:
        # на Windows дожимает хвост незавершённой последовательности
        if self._decoder is not None:
            self._emit(self._decoder.decode(b"", final=True))

    def _emit(self, text: str) -> None:
        if text:
            sys.stdout.write(text)
            sys.stdout.flush()
