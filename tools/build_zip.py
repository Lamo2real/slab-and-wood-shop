"""Packs the app for AWS Lambda: build/app.zip.

Takes only the listed kinds of files from the listed folders. It never walks through app/, so customers' data,
tests and local tools can't slip in. The same files always give the same bytes, so a deploy without changes does nothing.
"""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
PARTS = {"slab": {".py"}, "views": {".html"}, "admin": {".html", ".css", ".js", ".webmanifest", ".png"}}
NEEDED = {"slab/entry.py", "slab/jobs.py", "slab/web.py", "views/kassa.html", "admin/index.html", "seed.json"}


def files(app: Path = APP) -> list[Path]:
    found = [app / "seed.json"]
    for folder, kinds in PARTS.items():
        found += [f for f in (app / folder).iterdir() if f.suffix in kinds and not f.name.startswith(".")]
    # A link could point at private data outside the folders.
    if bad := [f.name for f in found if f.is_symlink() or not f.is_file()]:
        sys.exit(f"Not ordinary files: {', '.join(bad)}")
    if missing := NEEDED - {f.relative_to(app).as_posix() for f in found}:
        sys.exit(f"Missing: {', '.join(sorted(missing))}")
    return sorted(found, key=lambda f: f.relative_to(app).as_posix())


def build(out: Path, app: Path = APP) -> int:
    todo = files(app)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w") as z:
        for f in todo:
            name, data = f.relative_to(app).as_posix(), f.read_bytes()
            if f.suffix == ".py":
                compile(data, name, "exec")                          # stop here, not in the cloud
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))      # no real time, user or system in the file
            info.create_system, info.external_attr = 3, 0o100644 << 16
            z.writestr(info, data, zipfile.ZIP_DEFLATED, 9)
    return len(todo)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build" / "app.zip"
    print(f"{build(target)} files, {target.stat().st_size // 1024} kB: {target}")
