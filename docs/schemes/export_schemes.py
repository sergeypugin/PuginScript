from __future__ import annotations

# pyright: reportMissingTypeStubs=false, reportUnknownVariableType=false
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false
# pyright: reportAttributeAccessIssue=false

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from lxml import etree


SCHEMES_DIR = Path(__file__).resolve().parent
DEFAULT_DRAWIO = Path(r"C:\Program Files\draw.io\draw.io.exe")


def find_drawio() -> str:
    for name in ("draw.io", "drawio"):
        executable = shutil.which(name)
        if executable:
            return executable
    if DEFAULT_DRAWIO.is_file():
        return str(DEFAULT_DRAWIO)
    raise FileNotFoundError(
        "draw.io executable was not found; pass its path with --drawio"
    )


def _temp_svg(directory: Path) -> Path:
    with tempfile.NamedTemporaryFile(
        dir=directory,
        suffix=".svg",
        delete=False,
    ) as temporary:
        return Path(temporary.name)


def export_scheme(source: Path, drawio: str) -> Path:
    destination = source.with_suffix(".svg")
    raw_path = _temp_svg(source.parent)
    result_path = _temp_svg(source.parent)

    try:
        subprocess.run(
            [drawio, "-x", "-f", "svg", "-o", str(raw_path), str(source)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        parser = etree.XMLParser(
            load_dtd=False,
            no_network=True,
            resolve_entities=False,
            strip_cdata=False,
        )
        tree = etree.parse(str(raw_path), parser)
        formatted_svg = etree.tostring(
            tree,
            encoding="UTF-8",
            xml_declaration=True,
            pretty_print=True,
        )
        result_path.write_bytes(formatted_svg)
        os.replace(result_path, destination)
    except subprocess.CalledProcessError as error:
        details = error.stderr.strip() if error.stderr else ""
        raise RuntimeError(f"draw.io export failed for {source.name}: {details}") from error
    finally:
        raw_path.unlink(missing_ok=True)
        result_path.unlink(missing_ok=True)

    return destination


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export Draw.io schemes to formatted SVG files"
    )
    parser.add_argument(
        "schemes",
        nargs="*",
        help="scheme basenames (without extension); defaults to all .drawio files here",
    )
    parser.add_argument(
        "--drawio",
        help="path to the draw.io executable (auto-detected when omitted)",
    )
    args = parser.parse_args()

    if args.schemes:
        sources = [SCHEMES_DIR / f"{name}.drawio" for name in args.schemes]
        missing = [source.name for source in sources if not source.is_file()]
        if missing:
            parser.error(f"Draw.io file(s) not found: {', '.join(missing)}")
    else:
        sources = sorted(SCHEMES_DIR.glob("*.drawio"))

    if not sources:
        parser.error("no .drawio files found")

    drawio = args.drawio or find_drawio()
    for source in sources:
        destination = export_scheme(source, drawio)
        print(f"{source.name} -> {destination.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
