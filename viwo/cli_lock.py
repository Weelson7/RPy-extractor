"""The workspace lock of the CLI's writing commands (doc 12.3): `sanitize --apply` and `--undo`,
`capture`, `analyze` (a run), `patch`, `mod pack|apply` and `repack` hold the lock of the folder
they work in, as the server's routes do, so a second ViWo process on it answers `busy` naming
the lock file. A plan, a listing or a check only reads and takes none."""

from contextlib import contextmanager
from pathlib import Path

from viwo.core.pipeline.guard import guarded
from viwo.core.workspace import foreign, workspace_lock


@contextmanager
def held(folder: Path, game: Path | None = None, label: str = "workspace", writes: bool = True):
    """Hold `folder`'s workspace lock while the command works there; an owner that is gone
    does not block (`workspace._stale`). A command that writes runs the game-folder guard
    first, so no lock file ever lands in a game; one that only reads (a build's source) is
    held so no other process changes it meanwhile. A folder with files ViWo did not make gets
    no lock file: the command's own check refuses it or only reads it."""
    if writes:
        guarded(game, folder, label)
    if foreign(folder) or not (writes or folder.is_dir()):
        yield
        return
    with workspace_lock(folder):
        yield
