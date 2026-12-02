"""L3: a game ViWo knows stays read-only whichever game a run is about (doc 3.1; SQC-SAFE-10).

Properties, over random folders around random known games:

1. `guarded(game, folder)` with the run's own game also refuses exactly the folders that are,
   lie in or hold another game the guard knows (a remembered game, a store install, a patched
   copy). A patched copy's target that already is a patched copy passes (it is reused or
   patched in place), even remembered and carrying its store's marks; as a workspace, or with
   the folder inside it, it is refused.
2. Every CLI command that takes a game and a folder it writes, run for game B with that folder
   on, inside or holding a remembered game A, exits `refused` (3), names the game and leaves A's
   tree byte-identical; the same command into a free folder runs.
3. The API routes and the writers that take a target of their own (extract, patch, mod apply
   and pack, save-remaining, adopt, trash on a workspace made inside a game, the merger's
   output, the diag zip, an isolation session) refuse a target inside a known game and write
   nothing there.
"""

from __future__ import annotations

import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import homes, make_zip, runtime
from tests.test_cli import run
from tests.test_game_guard import INI, _game, _inputs, _state, _with_game
from viwo import cli
from viwo.cli import EXIT
from viwo.contracts import ViwoError
from viwo.contracts import workspace as ws
from viwo.core.pipeline import guard
from viwo.core.pipeline.guard import COPY, PATCHED, guarded

API_INI = "[startup]\nfeatures = extraction, sorting, merger, capture\n[plugins]\ngeneric = on\n"


def _known(root: Path, rng: random.Random) -> tuple[list[Path], list[Path], Path]:
    """Remembered games, store installs and a remembered patched copy of an Epic game."""
    known = []
    for i in range(4):
        game = root / f"lib{i % 2}" / f"G{i}" / rng.choice(["", "inner"])
        game.mkdir(parents=True, exist_ok=True)
        guarded(game, root / "elsewhere" / f"w{i}")  # what a run with the game does
        known.append(game.resolve())
    installs = [root / "steamapps" / "common" / "S", root / "gog", root / "epic"]
    for at, mark in zip(installs, ("", "goggame-1207.info", ".egstore")):
        at.mkdir(parents=True)
        if mark:
            (at / mark).mkdir()
    copy = root / "copies" / "c"
    for mark in (PATCHED, ".egstore"):  # a copy carries the store's marks it was copied with
        (copy / mark).mkdir(parents=True)
    guarded(copy, root / "elsewhere" / "wc")  # extracted to check it: remembered too
    return known, installs, copy


class GuardWithGamePathTests(unittest.TestCase):
    def test_the_other_known_games_are_refused_whatever_the_runs_own_game(self) -> None:
        rng = random.Random(71)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(guard, "REGISTER", [root / "games.json"]):
                known, installs, copy = _known(root, rng)
                own = root / "own" / "Game"
                own.mkdir(parents=True)
                places = [*known, *installs, copy, root / "lib0", root / "free", root / "copies"]
                for i in range(80):
                    base = rng.choice(places)
                    down = Path(*(f"n{rng.randrange(2)}" for _ in range(rng.randint(0, 2))))
                    folder, label = base / down, rng.choice(["workspace", COPY])
                    f = folder.resolve()
                    games = [*known, copy.resolve()]
                    bad = any(g == f or g in f.parents or f in g.parents for g in games)
                    bad = bad or base in installs or copy.resolve() in f.parents
                    reused = label == COPY and f == copy.resolve()
                    with self.subTest(folder=folder, label=label):
                        if reused or not bad:
                            self.assertEqual(guarded(own, folder, label), folder)
                            continue
                        with self.assertRaises(ViwoError) as err:
                            guarded(own, folder, label)
                        self.assertEqual(err.exception.code, "refused")
                        self.assertTrue(err.exception.hint)


class CommandsAroundAKnownGameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, homes(self.tmp.name))
        env.start()
        self.addCleanup(env.stop)
        (self.root / "rt").mkdir()
        self.rt = runtime(self.root / "rt", INI)
        boot = mock.patch.object(cli, "boot_for_cli", return_value=self.rt)
        boot.start()
        self.addCleanup(boot.stop)
        self.ini = str(self.root / "rt" / "test.ini")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, argv: list[str], folder: Path) -> tuple[int, str]:
        line = ["--quiet", "--ini", self.ini, *(str(folder) if a == "{P}" else a for a in argv)]
        code, _, err = run(line)
        return code, err

    def test_every_command_for_another_game_refuses_a_known_one(self) -> None:
        rng = random.Random(73)
        known = _game(self.root / "a", rng, set())
        guarded(known, self.root / "fine")  # SQC-SAFE-10 step 1: ViWo was given it
        game = _game(self.root / "b", rng, set())
        given = _inputs(self.root / "b", game)
        before = _state(known.parent)
        folders = [known, known / "data", known / "new" / "out", known.parent]
        for name, argv in _with_game(game, given, self.root / "ok").items():
            for folder in folders:
                code, err = self._run(argv, folder)
                with self.subTest(command=name, folder=folder):
                    self.assertEqual(code, EXIT["refused"], err)
                    self.assertIn("game folder", err)
                    self.assertNotIn("Traceback", err)
                    self.assertEqual(_state(known.parent), before)  # nothing made, nothing changed
        extract = _with_game(game, given, self.root / "ok")["extract"]
        self.assertEqual(self._run(extract, self.root / "free" / "ws")[0], 0)  # elsewhere: runs


class WritersAroundAKnownGameTests(unittest.TestCase):
    def setUp(self) -> None:
        from viwo.api.app import App

        self.tmp = tempfile.TemporaryDirectory()
        root = self.root = Path(self.tmp.name)
        self.rt = runtime(root, API_INI)
        self.app = App(self.rt, root / "test.ini")
        self.known = _game(root / "a", random.Random(79), set())
        self.inner = self.known / "out"  # a workspace made inside it before the guard knew
        (self.inner / "png").mkdir(parents=True)
        (self.inner / "png" / "x.png").write_bytes(b"\x89PNG")
        (self.inner / ws.MARKER).write_text("")
        guarded(self.known, root / "fine")
        self.game = _game(root / "b", random.Random(83), set())
        self.before = _state(self.known)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _refused(self, what: str, answer) -> None:
        with self.subTest(what=what):
            if isinstance(answer, dict):
                self.assertEqual((answer["success"], answer["code"]), (False, "refused"), answer)
            self.assertEqual(_state(self.known), self.before)

    def _raises(self, what: str, call) -> None:
        with self.assertRaises(ViwoError) as err:
            call()
        self.assertEqual(err.exception.code, "refused", what)
        self._refused(what, None)

    def test_api_routes_refuse_a_target_in_a_known_game(self) -> None:
        from viwo.api.handlers import POST

        app, inside, given = self.app, self.known / "new", _inputs(self.root / "b", self.game)
        app.set_workspace(inside)
        self._refused("extract", app.extract({"gamePath": str(self.game), "onExisting": "new"}))
        common = {"gamePath": str(self.game)}
        patch = {**common, "patchSet": str(given["set"]), "out": str(inside)}
        self._refused("patch", POST["/api/patch"](app, patch))
        mod = {**common, "action": "apply", "mod": str(given["mod"]), "copy": str(inside)}
        self._refused("mod apply", POST["/api/mod"](app, mod))
        copy = self.root / "pc"
        (copy / PATCHED).mkdir(parents=True)
        pack = {**common, "action": "pack", "mod": str(self.known / "m.zip"), "copy": str(copy)}
        self._refused("mod pack", POST["/api/mod"](app, pack))
        adopt = {"path": str(self.known), "confirm": True}
        self._refused("adopt", POST["/api/workspace/adopt"](app, adopt))
        app.set_workspace(self.inner)  # a workspace made inside the game: nothing moves there
        self._refused("trash", POST["/api/trash"](app, {"folder": "png"}))
        work = make_zip(self.root / "w" / "z.zip", {"a.png": b"\x89PNG"}).parent
        (work / ws.MARKER).write_text("")
        app.set_workspace(work)
        save = {"destinationPath": str(self.known / "data"), "all": True}
        self._refused("save-remaining", POST["/api/save-remaining-assets"](app, save))

    def test_writers_with_a_target_of_their_own_refuse_a_known_game(self) -> None:
        from viwo.core import diag, mods
        from viwo.core.isolation import session
        from viwo.core.merger.build import build

        copy = self.root / "pc"
        (copy / PATCHED).mkdir(parents=True)
        out = self.known / "data" / "new"
        self._raises("merger", lambda: build(self.rt, self.root, out, {}))
        self._raises("diag", lambda: diag.bundle(self.rt, self.root, out / "d.zip"))
        self._raises("mod pack", lambda: mods.pack(self.game, copy, out / "m.zip"))
        req = session.IsolateRequest(out)
        self._raises("isolation", lambda: session.start(self.rt, req))


if __name__ == "__main__":
    unittest.main()
