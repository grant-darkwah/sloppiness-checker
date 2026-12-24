"""The skill works from any folder, and its instructions only name commands and files that exist."""

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent / "skills" / "data-hygiene"
TEXT = (SKILL / "SKILL.md").read_text(encoding="utf-8")


def run(launcher: Path, *arguments: str, folder: str) -> subprocess.CompletedProcess:
    return subprocess.run([launcher, *arguments], cwd=folder, capture_output=True, text=True, timeout=60, check=False)


class Skill(unittest.TestCase):
    def test_the_launcher_works_through_a_link_from_another_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "installed").symlink_to(SKILL)
            Path(folder, "lab").mkdir()
            Path(folder, "lab", "README.md").write_text("# Orders\n", encoding="utf-8")
            done = run(Path(folder, "installed", "scripts", "hygiene"), "scan", ".", folder=str(Path(folder, "lab")))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("NOT CHECKED BY THIS SCAN", done.stdout)
        self.assertNotIn("isn't installed", done.stdout)

    def test_every_command_and_option_it_names_exists(self):
        known = {}
        for command in set(re.findall(r"`hygiene (\w+)", TEXT)):
            done = run(SKILL / "scripts" / "hygiene", command, "--help", folder=str(SKILL))
            self.assertEqual(done.returncode, 0, command)
            known[command] = done.stdout
        for command, rest in re.findall(r"`hygiene (\w+)([^`]*)`", TEXT):
            for option in re.findall(r"--[\w-]+", rest):
                self.assertIn(option, known[command], command)

    def test_every_file_it_names_exists(self):
        named = re.findall(r"\$\{CLAUDE_SKILL_DIR\}/([\w./-]+)", TEXT)
        self.assertIn("references/reviewer.md", named)
        for path in named:
            self.assertTrue((SKILL / path).is_file(), path)


if __name__ == "__main__":
    unittest.main()
