from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

from ..cad.exporter import export
from ..domain.drawing import Drawing, Requirements
from ..domain.entities import Symbol


def publish_bundle(drawing: Drawing, requirements: Requirements,
                   symbols: dict[str, Symbol], output: Path,
                   before_publish: Callable[[], None] | None = None) -> None:
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Refusing to overwrite {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".draftforge-") as stage:
        bundle = Path(stage) / "bundle"
        bundle.mkdir(mode=0o700)
        export(drawing, symbols, bundle)
        for name, model in [("drawing", drawing), ("requirements", requirements)]:
            (bundle / f"{name}.json").write_text(
                model.model_dump_json(indent=2, exclude_none=True) + "\n", encoding="utf-8")
        if before_publish is not None:
            before_publish()
        bundle.rename(output)
