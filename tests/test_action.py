"""The toolbar button's logic, driven without a running KiCad."""
import io
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "kicad", "plugin"))

import action  # noqa: E402
import runner  # noqa: E402


def _document(filename, project_path):
    return types.SimpleNamespace(
        board_filename=filename,
        project=types.SimpleNamespace(path=project_path))


class FakeKiCad:
    """The two calls the plugin makes, answering as KiCad 11.0.0-rc1 does."""

    def __init__(self, document, cli="/kicad/kicad-cli"):
        self._document, self._cli = document, cli

    def get_board(self):
        return types.SimpleNamespace(document=self._document)

    def get_kicad_binary_path(self, name):
        assert name == "kicad-cli"
        return self._cli


class BoardPathTest(unittest.TestCase):

    def test_joins_the_project_folder_and_the_board_filename(self):
        """KiCad sends a bare filename; the folder is on the project."""
        self.assertEqual(os.path.join("/work/demo", "demo.kicad_pcb"),
                         action.board_path(
                             _document("demo.kicad_pcb", "/work/demo")))

    def test_an_unsaved_board_has_no_path(self):
        """Joining would yield the project folder, which is not a board."""
        self.assertEqual("", action.board_path(_document("", "/work/demo")))


class CheckTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        with open(os.path.join(self.tmp.name, "demo.kicad_pcb"), "w") as fh:
            fh.write("(kicad_pcb)")
        self.kicad = FakeKiCad(_document("demo.kicad_pcb", self.tmp.name))
        environ = mock.patch.dict(os.environ)
        environ.start()
        self.addCleanup(environ.stop)
        os.environ.pop("KICAD_CLI", None)

    def _check(self, verdict):
        result = runner.Result(0, verdict, "", False)
        with mock.patch.object(runner, "run_check",
                               return_value=result) as run:
            return action.check(lambda: self.kicad), run

    def test_checks_the_board_open_in_kicad(self):
        (title, text), run = self._check({"passed": True})
        board = os.path.join(self.tmp.name, "demo.kicad_pcb")
        run.assert_called_once_with(board)
        self.assertIn("passed", title)
        self.assertIn(board, text)

    def test_a_blocked_board_is_not_titled_passed(self):
        (title, _), _ = self._check({"passed": False, "blocking": []})
        self.assertNotIn("passed", title)

    def test_no_verdict_is_titled_unverified(self):
        (title, _), _ = self._check(None)
        self.assertIn("unverified", title)

    def test_uses_the_kicad_cli_of_the_kicad_that_launched_it(self):
        """With two KiCads installed, PATH may find the other one."""
        self._check({"passed": True})
        self.assertEqual("/kicad/kicad-cli", os.environ["KICAD_CLI"])

    def test_keeps_a_kicad_cli_the_user_chose(self):
        os.environ["KICAD_CLI"] = "/mine/kicad-cli"
        self._check({"passed": True})
        self.assertEqual("/mine/kicad-cli", os.environ["KICAD_CLI"])

    def test_an_unsaved_board_says_to_save_it(self):
        self.kicad = FakeKiCad(_document("", self.tmp.name))
        title, text = action.check(lambda: self.kicad)
        self.assertIn("unverified", title)
        self.assertIn("has not been saved", text)

    def test_an_unreachable_kicad_is_reported_not_raised(self):
        """A plugin that dies silently leaves the user believing the board
        was checked."""
        def connect():
            raise ConnectionError("no socket")
        title, text = action.check(connect)
        self.assertIn("unverified", title)
        self.assertIn("no socket", text)


class NoTkTest(unittest.TestCase):

    def test_without_tkinter_the_result_goes_to_stderr(self):
        """KiCad shows a plugin's stderr in its status bar. Some Pythons ship
        without Tk, and the verdict must not vanish there."""
        err = io.StringIO()
        with mock.patch.dict(sys.modules, {"tkinter": None}), \
                mock.patch.object(action, "check",
                                  return_value=("title", "the verdict")), \
                redirect_stderr(err):
            code = action.main()
        self.assertEqual(1, code)
        self.assertIn("the verdict", err.getvalue())
        self.assertIn("tkinter", err.getvalue())


if __name__ == "__main__":
    unittest.main()
