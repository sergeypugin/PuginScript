"""Точка входа команды `python -m src.machine`."""

import sys

from src.machine.cli import main

if __name__ == "__main__":
    sys.exit(main())
