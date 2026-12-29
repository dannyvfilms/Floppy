"""The C-ROW text check finds long explanations in Python and JavaScript."""

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

_PATH = Path(__file__).resolve().parents[3] / "scripts" / "check_ui_copy.py"
_SPEC = importlib.util.spec_from_file_location("check_ui_copy", _PATH)
check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check)

LONG = "This explanation is far too long to sit on one phone line."
SHORT = "Fits on one line."


class UICopyCheckTests(SimpleTestCase):
    """Cover the shapes the server builds explanatory text in."""

    def found(self, source, path="src/users/provider_forms.py"):
        """Return the over-long strings in one source file."""
        return list(check.long_copy(path, source))

    def test_python_form_shapes(self):
        """Dict keys, later assignments and keyword arguments are all read."""
        for source in (
            f'field = {{"help": _("{LONG}")}}',
            f'form["intro"] = _("{LONG}")',
            f'row(detail=_("{LONG}"))',
            f'field = {{"help": _("{SHORT}") if ok else _("{LONG}")}}',
        ):
            with self.subTest(source=source):
                self.assertEqual(self.found(source), [LONG])

    def test_joined_sentences_count_together(self):
        """Two short sentences shown as one paragraph are one long text."""
        source = 'form["intro"] = " ".join([_("Twenty five characters.."), _("Twenty five characters..")])'

        self.assertEqual(len(self.found(source)), 1)

    def test_filled_names_count(self):
        """A placeholder stands for the name that replaces it."""
        source = 'x = {"help": _("Connected as %(name)s to the account you linked") % n}'

        self.assertEqual(len(self.found(source)), 1)

    def test_javascript_attributes_and_properties(self):
        """JSX attributes and object literals are read."""
        for source in (f'<Group intro="{LONG}" />', f"const f = {{ help: t('{LONG}') }};"):
            with self.subTest(source=source):
                self.assertEqual(self.found(source, "frontend/ui/Group.jsx"), [LONG])

    def test_short_and_unrelated_text_passes(self):
        """Short text, other keys and test files are not reported."""
        self.assertEqual(self.found(f'field = {{"help": _("{SHORT}")}}'), [])
        self.assertEqual(self.found(f'field = {{"message": _("{LONG}")}}'), [])
        self.assertEqual(
            self.found(f'x = {{"help": "{LONG}"}}', "src/users/tests/test_x.py"), []
        )

    def test_a_changed_binary_file_is_skipped(self):
        """An edited image must not be read as text."""
        with tempfile.TemporaryDirectory() as repo:

            def git(*args):
                identity = ["-c", "user.name=t", "-c", "user.email=t@t"]
                subprocess.run(  # noqa: S603
                    ["git", *identity, "-c", "commit.gpgsign=false", *args],  # noqa: S607
                    cwd=repo, check=True, capture_output=True,
                )

            image = Path(repo, "icon.png")
            image.write_bytes(b"\x89PNG\x00\xff")
            git("init", "-q")
            git("add", "-A")
            git("commit", "-qm", "base")
            image.write_bytes(b"\x89PNG\x00\xfe")

            result = subprocess.run(  # noqa: S603
                [sys.executable, str(_PATH), "HEAD"],
                cwd=repo, capture_output=True, text=True, check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
