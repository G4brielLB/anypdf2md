"""A failed save puts the earlier files back, or says where they are."""

from __future__ import annotations

from pathlib import Path

import pytest

from anypdf2md.services import writer


def _folders(root: Path) -> tuple[Path, Path, Path]:
    new, destination = root / "new", root / "doc"
    for folder, text in ((new, "new"), (destination, "old")):
        folder.mkdir()
        for name in ("a.md", "b.json", "c.pdf"):
            (folder / name).write_text(text)
    return new, destination, root / "old"


@pytest.mark.parametrize("locked_forever", [False, True])
def test_locked_file_never_destroys_the_earlier_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, locked_forever: bool
) -> None:
    new, destination, old = _folders(tmp_path)
    monkeypatch.setattr(writer, "_UNDO_WAIT_SECONDS", 0)
    replace, failures = Path.replace, 0

    def _replace(self: Path, target: Path) -> Path:
        nonlocal failures
        if self == new / "c.pdf":
            raise PermissionError("locked")
        if self == old / "b.json" and target == destination / "b.json":
            failures += 1
            if locked_forever or failures < 3:
                raise PermissionError("locked")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", _replace)
    with pytest.raises(OSError, match="earlier files" if locked_forever else "locked"):
        writer.replace_files(new, destination, old)
    assert (destination / "a.md").read_text() == "old"
    kept = destination / "earlier files" if locked_forever else destination
    assert (kept / "b.json").read_text() == "old"
