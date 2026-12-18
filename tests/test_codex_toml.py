"""TOML patch outcomes; expectations from design-A §§1–2 and remeasure-A3."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CodexTomlPatchTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="codex-toml-")
        self.old_env = dict(os.environ)
        root = Path(self.temp.name)
        os.environ.update(HOME=str(root / "home"), CODEX_HOME=str(root / "codex"), AGENT_HUD_HOME=str(root / "hud"))
        for directory in ("home", "codex", "hud"):
            (root / directory).mkdir()
        spec = importlib.util.spec_from_file_location("codex_toml_hud", ROOT / "server.py")
        self.hud = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.hud)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        self.temp.cleanup()

    def test_existing_table_preserves_comments_crlf_and_other_values(self):
        # design-A §2: edit only the chosen value, preserving original layout.
        source = '# top\r\n[plugins."plug@mkt"]\r\nenabled = true # keep\r\nother = "value"\r\n\r\n[[skills.config]]\r\nname = "one"\r\nenabled = false\r\n'
        result = self.hud._codex_toml_patch(source, ("plugins", "plug@mkt", "enabled"), False)
        self.assertEqual(result, source.replace('enabled = true # keep', 'enabled = false # keep'))
        self.assertEqual(tomllib.loads(result)["skills"]["config"], [{"name": "one", "enabled": False}])

    def test_dotted_inline_and_table_forms_change_only_target(self):
        # remeasure-A3: all three forms have the same Codex effect.
        cases = [
            ('plugins."plug@mkt".enabled = true\n', 'plugins."plug@mkt".enabled = false\n'),
            ('plugins = {"plug@mkt" = {enabled = true, tag = "x"}}\n', 'plugins = {"plug@mkt" = {enabled = false, tag = "x"}}\n'),
            ('[plugins."plug@mkt"]\nenabled = true\n', '[plugins."plug@mkt"]\nenabled = false\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                result = self.hud._codex_toml_patch(source, ("plugins", "plug@mkt", "enabled"), False)
                self.assertEqual(result, expected)

    def test_insert_in_existing_inline_and_new_table(self):
        # design-A §2: preserve sibling values and array-of-table order.
        source = 'plugins = {"plug@mkt" = {tag = "x"}}\n[[skills.config]]\nname="a"\n[[skills.config]]\nname="b"\n'
        result = self.hud._codex_toml_patch(source, ("plugins", "plug@mkt", "enabled"), False)
        parsed = tomllib.loads(result)
        self.assertEqual(parsed["plugins"]["plug@mkt"], {"tag": "x", "enabled": False})
        self.assertEqual(parsed["skills"]["config"], [{"name": "a"}, {"name": "b"}])
        self.assertIn('tag = "x"', result)
        result = self.hud._codex_toml_patch(source, ("skills", "bundled", "enabled"), False)
        self.assertEqual(tomllib.loads(result)["skills"]["bundled"]["enabled"], False)
        self.assertEqual(tomllib.loads(result)["skills"]["config"], [{"name": "a"}, {"name": "b"}])

    def test_absent_key_removal_and_reject_invalid_or_wrong_types(self):
        # design-A §2: delete only HUD's key; invalid data must stop before writing.
        source = '[plugins."plug@mkt"]\nother="kept"\nenabled=false\n'
        result = self.hud._codex_toml_patch(source, ("plugins", "plug@mkt", "enabled"), self.hud.AGY_ABSENT)
        self.assertEqual(tomllib.loads(result)["plugins"]["plug@mkt"], {"other": "kept"})
        for bad in ('[plugins.\n', '[plugins."plug@mkt"]\nenabled="no"\n', 'plugins = []\n'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.hud._codex_toml_patch(bad, ("plugins", "plug@mkt", "enabled"), False)

    def test_inline_removal_preserves_siblings_in_every_position(self):
        # design-A §2: release removes the owned key without losing user siblings.
        for body in ('enabled=false, first=1, last=2', 'first=1, enabled=false, last=2', 'first=1, last=2, enabled=false', 'enabled=false'):
            with self.subTest(body=body):
                source = 'plugins = {"plug@mkt" = {' + body + '}}\n'
                result = self.hud._codex_toml_patch(source, ("plugins", "plug@mkt", "enabled"), self.hud.AGY_ABSENT)
                old = tomllib.loads(source); new = tomllib.loads(result)
                del old["plugins"]["plug@mkt"]["enabled"]
                self.assertEqual(new, old)

    def test_nested_dotted_addition_keeps_unrelated_multiline_data(self):
        # design-A §2: unrelated arrays, multiline values and comments remain byte-for-byte.
        source = '# lead\ntitle = """long\ntext"""\n[plugins]\n"plug@mkt".tag = "x" # user\n[[skills.config]]\nname = "a"\n[[skills.config]]\nname = "b"\n'
        result = self.hud._codex_toml_patch(source, ("plugins", "plug@mkt", "enabled"), True)
        self.assertIn('title = """long\ntext"""', result)
        self.assertIn('"plug@mkt".tag = "x" # user', result)
        data = tomllib.loads(result)
        self.assertEqual(data["plugins"]["plug@mkt"], {"tag": "x", "enabled": True})
        self.assertEqual(data["skills"]["config"], [{"name": "a"}, {"name": "b"}])

    def test_commented_key_is_not_deleted(self):
        # A user's comment cannot be removed as a side effect of release.
        source = '[skills.bundled]\nenabled = false # my note\n'
        with self.assertRaises(ValueError):
            self.hud._codex_toml_patch(source, ("skills", "bundled", "enabled"), self.hud.AGY_ABSENT)


if __name__ == "__main__":
    unittest.main()
