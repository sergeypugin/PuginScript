"""Golden-тесты модели: прогоны примеров сверяются с эталонами TOML.

Эталоны собирает tests/generate_goldens.py; состав папки -- исходник,
.bin, .lst, .toml с шапкой прогона (config, input, output, results)
и .journal.toml с журналом команд.
"""

import tomllib
from pathlib import Path
from typing import Any

import pytest

from src.isa import REGISTER_COUNT, SP_REGISTER
from src.machine.config import RAM_SIZE
from src.machine.machine import Machine
from src.machine.pipeline import PipelineMachine
from src.translator.codegen import Translation, codegen, listing
from src.translator.parser import parse
from src.translator.semantic import check
from tests.generate_goldens import journal_excerpt

_HERE = Path(__file__).resolve().parent
_GOLDEN = _HERE.parent / "machine_goldens"
_FOLDERS = sorted(path for path in _GOLDEN.iterdir() if path.is_dir())


def _golden_toml(folder: Path) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for name in (f"{folder.name}.toml", f"{folder.name}.journal.toml"):
        with (folder / name).open("rb") as file:
            data.update(tomllib.load(file))
    return data


def _translation(folder: Path) -> Translation:
    program = parse(str(folder / f"{folder.name}.ps"))
    result = check(program)
    assert not result.errors, folder.name
    return codegen(program, result)


@pytest.mark.parametrize("folder", _FOLDERS, ids=[path.name for path in _FOLDERS])
def test_translation_matches_golden(folder: Path) -> None:
    translation = _translation(folder)
    assert translation.binary == (folder / f"{folder.name}.bin").read_bytes()
    assert listing(translation) + "\n" == (folder / f"{folder.name}.lst").read_text(
        encoding="utf-8"
    )
    assert _golden_toml(folder)["config"] == {"mode": "base"}


@pytest.mark.parametrize("folder", _FOLDERS, ids=[path.name for path in _FOLDERS])
def test_source_copies_match_examples(folder: Path) -> None:
    """Копия исходника в папке эталона синхронна с examples."""
    examples = _HERE.parents[2] / "examples"
    assert (folder / f"{folder.name}.ps").read_text(encoding="utf-8") == (
        (examples / f"{folder.name}.ps").read_text(encoding="utf-8")
    )
    for include in folder.glob("*.h"):
        assert include.read_text(encoding="utf-8") == (
            (examples / include.name).read_text(encoding="utf-8")
        )


@pytest.mark.parametrize("folder", _FOLDERS, ids=[path.name for path in _FOLDERS])
def test_base_run_matches_golden(folder: Path) -> None:
    golden = _golden_toml(folder)
    translation = _translation(folder)
    input_data = golden["input"]["data"].encode("utf-8")

    base = Machine.from_bin(translation.binary, input_data)
    base.run()

    results = golden["results"]
    assert base.stop_kind is not None
    assert base.stop_kind.value == results["stop"]
    assert base.trap_code == results.get("trap_code")
    assert base.exit_code == results["exit_code"]
    assert base.ticks == results["ticks"]
    assert bytes(base.dp.pmio.output).decode("utf-8") == golden["output"]["data"]


@pytest.mark.parametrize("folder", _FOLDERS, ids=[path.name for path in _FOLDERS])
def test_journal_matches_golden(folder: Path) -> None:
    golden = _golden_toml(folder)
    translation = _translation(folder)
    input_data = golden["input"]["data"].encode("utf-8")

    base = Machine.from_bin(translation.binary, input_data)
    base.run()

    registers = [0] * REGISTER_COUNT
    registers[SP_REGISTER] = RAM_SIZE
    rows: list[dict[str, object]] = []
    for entry in base.journal:
        changed = {
            f"R{i}": entry.registers[i]
            for i in range(REGISTER_COUNT)
            if entry.registers[i] != registers[i]
        }
        registers = list(entry.registers)
        rows.append({
            "pc": entry.pc,
            "ticks": entry.ticks,
            "mnemonic": entry.mnemonic,
            "src": translation.source_map[entry.pc] or "gen",
            "ops": list(entry.ops),
            "chg": changed,
        })
    head, tail, _ = journal_excerpt(rows)
    assert head + tail == golden["journal"]


@pytest.mark.parametrize("folder", _FOLDERS, ids=[path.name for path in _FOLDERS])
def test_pipeline_run_matches_golden(folder: Path) -> None:
    golden = _golden_toml(folder)
    translation = _translation(folder)
    input_data = golden["input"]["data"].encode("utf-8")

    base = Machine.from_bin(translation.binary, input_data)
    base.run()
    pipeline = PipelineMachine.from_bin(translation.binary, input_data)
    pipeline.run()

    assert pipeline.ticks == golden["results"]["ticks_pipeline"]
    assert pipeline.stop_kind is base.stop_kind
    assert pipeline.trap_code == base.trap_code
    assert pipeline.exit_code == base.exit_code
    assert pipeline.dp.registers.values == base.dp.registers.values
    base_trace = [(entry.pc, entry.ops, entry.registers) for entry in base.journal]
    pipeline_trace = [(entry.pc, entry.ops, entry.registers) for entry in pipeline.journal]
    assert pipeline_trace == base_trace
    assert pipeline.dp.ram.as_bytes() == base.dp.ram.as_bytes()
    assert pipeline.dp.pmio.output == base.dp.pmio.output
    assert pipeline.dp.pmio.input_exhausted == base.dp.pmio.input_exhausted
    assert pipeline.dp.pmio.fault == base.dp.pmio.fault
