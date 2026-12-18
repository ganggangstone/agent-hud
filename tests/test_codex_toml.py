"""TOML patch outcomes; expectations from design-A §§1–2 and remeasure-A3."""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import tomllib
import unittest
import urllib.request
import socketserver
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class CodexTomlPatchTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="codex-toml-")
        self.old_env = dict(os.environ)
        root = Path(self.temp.name).resolve()
        os.environ.update(HOME=str(root / "home"), CODEX_HOME=str(root / "codex"), AGENT_HUD_HOME=str(root / "hud"))
        for directory in ("home", "codex", "hud", "project"):
            (root / directory).mkdir()
        self.project = root / "project"
        self.config = self.project / ".codex/config.toml"
        subprocess.run(["git", "-C", str(self.project), "init", "-q"], check=True)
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

    def test_plan_apply_release_preserves_original_bytes(self):
        # design-A §§2,5: restore only HUD-owned keys and the unchanged original bytes.
        self.config.parent.mkdir()
        original = b'# user\r\n[plugins."plug@mkt"]\r\nenabled=true # value\r\nother="kept"'
        self.config.write_bytes(original)
        desired = {json.dumps(["plugins", "plug@mkt", "enabled"]): False,
                   json.dumps(["skills", "bundled", "enabled"]): False}
        plan = self.hud._codex_toml_plan(str(self.project), desired)
        self.assertFalse(self.hud._agy_exclude_apply(plan)[0])
        self.assertEqual(self.config.read_bytes(), original)
        self.assertTrue(self.hud._agy_exclude_apply(plan, approved=True)[0])
        self.assertEqual(tomllib.loads(self.config.read_text())["plugins"]["plug@mkt"]["enabled"], False)
        release = self.hud._codex_toml_plan(str(self.project), {})
        self.assertTrue(self.hud._agy_exclude_apply(release, approved=True)[0])
        self.assertEqual(self.config.read_bytes(), original)

    def test_created_config_git_rule_is_owned_and_removed_on_release(self):
        # design-A §3: hide only a newly created HUD-owned file, preserving user rules.
        exclude = self.project / '.git/info/exclude'
        original = exclude.read_text() + '\n# user rule\n/user-private\n'
        exclude.write_text(original)
        desired = {json.dumps(['skills', 'bundled', 'enabled']): False}
        plan = self.hud._codex_toml_plan(str(self.project), desired)
        self.assertEqual(plan['files'][0]['git_exclude'], '/.codex/config.toml')
        self.assertTrue(self.hud._agy_exclude_apply(plan, approved=True)[0])
        self.assertIn('/.codex/config.toml\n', exclude.read_text())
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {}), approved=True)[0])
        self.assertEqual(exclude.read_text(), original)

    def test_user_changes_created_config_relinquish_git_rule(self):
        # design-A §3: user adoption removes HUD's shared Git ignore rule.
        desired = {json.dumps(['skills', 'bundled', 'enabled']): False}
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), desired), approved=True)[0])
        self.config.write_text(self.config.read_text() + '\n# user edit\n')
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {}), approved=True)[0])
        self.assertTrue(self.config.exists())
        self.assertNotIn('/.codex/config.toml\n', (self.project / '.git/info/exclude').read_text())

    def test_worktrees_share_git_rule_until_last_release(self):
        # design-A §3: the shared exclusion is the union of owned worktree files.
        git = ['git', '-C', str(self.project)]
        subprocess.run(git + ['config', 'user.name', 'Test'], check=True)
        subprocess.run(git + ['config', 'user.email', 'test@example.invalid'], check=True)
        (self.project / 'README').write_text('base\n')
        subprocess.run(git + ['add', 'README'], check=True)
        subprocess.run(git + ['commit', '-qm', 'base'], check=True)
        other = self.project.parent / 'other'
        subprocess.run(git + ['worktree', 'add', '--detach', str(other)], check=True, capture_output=True)
        desired = {json.dumps(['skills', 'bundled', 'enabled']): False}
        for checkout in (self.project, other):
            self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(checkout), desired), approved=True)[0])
        exclude = self.project / '.git/info/exclude'
        self.assertIn('/.codex/config.toml\n', exclude.read_text())
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {}), approved=True)[0])
        self.assertIn('/.codex/config.toml\n', exclude.read_text())
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(other), {}), approved=True)[0])
        self.assertNotIn('/.codex/config.toml\n', exclude.read_text())

    def test_symlink_git_exclude_does_not_block_existing_config(self):
        # D8: no Git rule is needed for an existing user file.
        self.config.parent.mkdir()
        self.config.write_text('# existing\n')
        exclude = self.project / '.git/info/exclude'
        external = self.project.parent / 'user-exclude'
        external.write_text('# user\n')
        exclude.unlink()
        exclude.symlink_to(external)
        desired = {json.dumps(['skills', 'bundled', 'enabled']): False}
        plan = self.hud._codex_toml_plan(str(self.project), desired)
        self.assertIsNone(plan['files'][0]['git_exclude'])
        self.assertTrue(self.hud._agy_exclude_apply(plan, approved=True)[0])
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {}), approved=True)[0])
        self.assertEqual(self.config.read_text(), '# existing\n')
        self.assertEqual(external.read_text(), '# user\n')

    def test_command_omits_bundled_only_for_trusted_project_setting(self):
        # Codex 0.177.4 remeasure-A3: project bundled=false applies only when trusted.
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        regular = codex / 'skills/regular/SKILL.md'
        regular.parent.mkdir(parents=True)
        regular.write_text('---\nname: regular\ndescription: test\n---\nbody\n')
        self.config.parent.mkdir()
        self.config.write_text('[skills.bundled]\nenabled = false\n')
        user_config = codex / 'config.toml'
        user_config.write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        entry = {'skills': [], 'plugins': []}
        command = self.hud._codex_command(str(self.project), entry)
        self.assertNotIn(str(builtin), command)
        self.assertIn(str(regular), command)
        index = self.hud._skill_root_index(str(self.project))
        self.assertFalse(any(row['name'] == 'builtin' and 'Codex' in row['agents'] for row in index.values()))
        user_config.write_text(f'[projects."{self.project}"]\ntrust_level="untrusted"\n')
        self.assertIn(str(builtin), self.hud._codex_command(str(self.project), entry))

    def test_tracked_absent_invalid_and_symlink_files(self):
        # isol approval decision and design-A §§2–3: no writes without the required approval.
        key = json.dumps(["skills", "bundled", "enabled"])
        desired = {key: False}
        fresh = self.hud._codex_toml_plan(str(self.project), desired)
        self.assertTrue(self.hud._agy_exclude_apply(fresh, approved=True)[0])
        self.assertTrue(self.config.exists())
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {}), approved=True)[0])
        self.assertFalse(self.config.exists())
        self.config.write_text('# user\n')
        subprocess.run(["git", "-C", str(self.project), "add", ".codex/config.toml"], check=True)
        plan = self.hud._codex_toml_plan(str(self.project), desired)
        self.assertFalse(self.hud._agy_exclude_apply(plan, approved=True)[0])
        self.assertEqual(self.config.read_text(), '# user\n')
        self.assertTrue(self.hud._agy_exclude_apply(plan, approved=True, approved_paths=[".codex/config.toml"])[0])
        self.config.write_text('[broken\n')
        self.assertTrue(self.hud._codex_toml_plan(str(self.project), {})["files"][0]["blocked"])
        self.config.unlink()
        other = self.project.parent / 'untouched'; other.write_text('safe')
        self.config.symlink_to(other)
        self.assertTrue(self.hud._codex_toml_plan(str(self.project), desired)["files"][0]["blocked"])
        self.assertEqual(other.read_text(), 'safe')

    def test_interruption_uses_existing_pending_recovery(self):
        # design-A §5: interruption retains a recovery record and reverses only this write.
        plan = self.hud._codex_toml_plan(str(self.project), {json.dumps(["skills", "bundled", "enabled"]): False})
        with patch.object(self.hud, "_agy_exclude_finalize_locked", side_effect=SystemExit("stop")):
            with self.assertRaises(SystemExit):
                self.hud._agy_exclude_apply(plan, approved=True)
        self.assertTrue(self.config.exists())
        self.assertTrue(self.hud._agy_exclude_recover(str(self.project))[0])
        self.assertFalse(self.config.exists())

    def test_combined_pending_recovery_restores_both_files_and_legacy_works(self):
        # isol 3b decision: one journal restores Codex then agy; old journals remain readable.
        agy = self.project / '.agents/skills.json'
        agy.parent.mkdir()
        agy.write_text('{"exclude": ["outer"]}\n')
        self.config.parent.mkdir()
        self.config.write_text('[skills.bundled]\nenabled=false\n')
        agents = {
            'agy': {'previous': {}, 'next': {}, 'next_excludes': [], 'stage': 'written', 'writes': [
                {'path': '.agents/skills.json', 'before': None, 'after': agy.read_text()}]},
            'codex': {'previous': {}, 'next': {}, 'next_excludes': [], 'stage': 'written', 'writes': [
                {'path': '.codex/config.toml', 'before': None, 'after': self.config.read_text()}]},
        }
        journal = {'id': 'test', 'identity': self.hud._checkout_identity(str(self.project)), 'agents': agents}
        self.hud.write_json(self.hud.SETS_FILE + '.restore', {str(self.project): {'agy_pending': journal}})
        self.assertEqual(set(self.hud._group_pending_writes(journal)[i]['path'] for i in range(2)),
                         {'.agents/skills.json', '.codex/config.toml'})
        self.assertTrue(self.hud._agy_exclude_recover(str(self.project))[0])
        self.assertFalse(agy.exists())
        self.assertFalse(self.config.exists())
        agy.write_text('{"exclude": ["outer"]}\n')
        legacy = dict(agents['agy'], identity=self.hud._checkout_identity(str(self.project)))
        self.hud.write_json(self.hud.SETS_FILE + '.restore', {str(self.project): {'agy_pending': legacy}})
        self.assertTrue(self.hud._agy_exclude_recover(str(self.project))[0])
        self.assertFalse(agy.exists())

    def test_combined_write_failure_and_interruption_restore_both(self):
        # isol 3b decision: both records precede writes and a Codex failure restores agy.
        project = str(self.project)
        agy = self.hud._agy_exclude_plan(project, {'skills': [], 'agy_plugins': None},
                                         {'skills': ['outside'], 'plugins': []}, kinds=['skills'])
        codex = self.hud._codex_toml_plan(project, {json.dumps(['skills', 'bundled', 'enabled']): False})
        original = self.hud._replace_text
        def fail_codex(path, *args, **kwargs):
            if str(path).endswith('.codex/config.toml'):
                raise OSError('injected Codex write failure')
            return original(path, *args, **kwargs)
        with patch.object(self.hud, '_replace_text', side_effect=fail_codex):
            ok, error = self.hud._group_apply_agent_plans([agy, codex], [], 'approved', 'work')
        self.assertFalse(ok)
        self.assertIn('injected', error)
        self.assertFalse((self.project / '.agents/skills.json').exists())
        self.assertFalse(self.config.exists())
        self.assertNotIn('agy_pending', self.hud._agy_restore_read().get(project, {}))
        def stop_codex(path, *args, **kwargs):
            if str(path).endswith('.codex/config.toml'):
                raise SystemExit('interrupted')
            return original(path, *args, **kwargs)
        agy = self.hud._agy_exclude_plan(project, {'skills': [], 'agy_plugins': None},
                                         {'skills': ['outside'], 'plugins': []}, kinds=['skills'])
        codex = self.hud._codex_toml_plan(project, {json.dumps(['skills', 'bundled', 'enabled']): False})
        with patch.object(self.hud, '_replace_text', side_effect=stop_codex):
            with self.assertRaises(SystemExit):
                self.hud._group_apply_agent_plans([agy, codex], [], 'approved', 'work')
        pending = self.hud._agy_restore_read()[project]['agy_pending']
        self.assertEqual(set(pending['agents']), {'agy', 'codex'})
        self.assertEqual(pending['agents']['agy']['stage'], 'written')
        self.assertEqual(pending['agents']['codex']['stage'], 'prepared')
        self.assertTrue(self.hud._agy_exclude_recover(project)[0])
        self.assertFalse((self.project / '.agents/skills.json').exists())
        self.assertFalse(self.config.exists())

    def test_release_preserves_user_edits_and_drops_ownership(self):
        # design-A §2: user changes after HUD writes are preserved on release.
        self.config.parent.mkdir()
        self.config.write_text('[plugins."plug@mkt"]\nenabled = true\nother = "before"\n')
        key = json.dumps(["plugins", "plug@mkt", "enabled"])
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {key: False}), approved=True)[0])
        self.config.write_text(self.config.read_text().replace('other = "before"', 'other = "user edit"').replace('enabled = false', 'enabled = true'))
        result = self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {}), approved=True)
        self.assertTrue(result[0], result)
        self.assertEqual(tomllib.loads(self.config.read_text())["plugins"]["plug@mkt"], {"enabled": True, "other": "user edit"})
        saved = self.hud._agy_restore_read().get(str(self.project), {})
        self.assertFalse(saved.get("codex"))

    def test_unchanged_user_value_is_not_owned(self):
        # design-A §2: an already satisfied user value does not become HUD-owned.
        self.config.parent.mkdir()
        original = '[skills.bundled]\nenabled = false # user\n'
        self.config.write_text(original)
        key = json.dumps(["skills", "bundled", "enabled"])
        plan = self.hud._codex_toml_plan(str(self.project), {key: False})
        self.assertTrue(self.hud._agy_exclude_apply(plan, approved=True)[0])
        self.assertFalse(self.hud._agy_restore_read().get(str(self.project), {}).get("codex"))
        self.assertEqual(self.config.read_text(), original)

    def test_unapproved_group_off_preserves_codex_ownership(self):
        # design-A §§3,5: legacy apply/OFF does not write Codex or discard its restore record.
        key = json.dumps(["skills", "bundled", "enabled"])
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {key: False}), approved=True)[0])
        before = self.config.read_bytes()
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        self.assertTrue(self.hud.assign_set("work", str(self.project))[0])
        self.assertTrue(self.hud.assign_set("", str(self.project))[0])
        self.assertEqual(self.config.read_bytes(), before)
        self.assertTrue(self.hud._agy_restore_read().get(str(self.project), {}).get("codex"))

    def test_changed_file_requires_a_new_plan(self):
        # design-A §3: recheck file contents immediately before an approved write.
        self.config.parent.mkdir()
        self.config.write_text('# initial\n')
        key = json.dumps(["skills", "bundled", "enabled"])
        plan = self.hud._codex_toml_plan(str(self.project), {key: False})
        self.config.write_text('# changed by user\n')
        ok, error = self.hud._agy_exclude_apply(plan, approved=True)
        self.assertFalse(ok)
        self.assertIn('plan changed', error)
        self.assertEqual(self.config.read_text(), '# changed by user\n')

    def test_codex_write_and_release_preserve_existing_agy_ownership(self):
        # design-A §5: reusing the transaction record must not consume another agent's ownership.
        agy_plan = self.hud._agy_exclude_plan(str(self.project), {"skills": [], "agy_plugins": None},
                                              {"skills": ["outside"], "plugins": []}, kinds=["skills"])
        self.assertTrue(self.hud._agy_exclude_apply(agy_plan, approved=True)[0])
        agy_file = self.project / '.agents/skills.json'
        before_file = agy_file.read_bytes()
        before_owner = self.hud._agy_restore_read()[str(self.project)]["agy"]
        key = json.dumps(["skills", "bundled", "enabled"])
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {key: False}), approved=True)[0])
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {}), approved=True)[0])
        self.assertEqual(agy_file.read_bytes(), before_file)
        self.assertEqual(self.hud._agy_restore_read()[str(self.project)]["agy"], before_owner)

    def test_actual_codex_plugin_and_builtin_disappear_then_return(self):
        # remeasure-A3 and design-A §7: local Codex prompt input changes after approved apply and OFF.
        codex = Path(os.environ["CODEX_HOME"])
        plugin = codex / 'plugins/cache/mkt/plug/1.0.0'
        skill = plugin / 'skills/zz-codex-engine/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('---\nname: zz-codex-engine\ndescription: sentinel\n---\nbody\n')
        manifest = plugin / '.codex-plugin/plugin.json'; manifest.parent.mkdir()
        manifest.write_text('{"name":"plug","version":"1.0.0"}')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n[plugins."plug@mkt"]\nenabled=true\n')
        def names():
            proc = subprocess.run(['codex', 'debug', 'prompt-input', 'hello'], cwd=self.project,
                                  env=os.environ.copy(), check=True, text=True, capture_output=True, timeout=30)
            return set(re.findall(r'- ([A-Za-z0-9:_-]+): \(file', proc.stdout))
        before = names()
        self.assertIn('plug:zz-codex-engine', before)
        self.assertIn('imagegen', before)
        desired = {json.dumps(['plugins', 'plug@mkt', 'enabled']): False,
                   json.dumps(['skills', 'bundled', 'enabled']): False}
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), desired), approved=True)[0])
        after = names()
        self.assertNotIn('plug:zz-codex-engine', after)
        self.assertNotIn('imagegen', after)
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {}), approved=True)[0])
        restored = names()
        self.assertIn('plug:zz-codex-engine', restored)
        self.assertIn('imagegen', restored)

    def test_codex_plugin_selection_round_trips_across_group_interfaces(self):
        # design-A §1: null is unmanaged, [] selects none; edits change the definition fingerprint.
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": []}}))
        original = self.hud._group_definition_hash(self.hud.read_sets()["work"])
        self.assertTrue(self.hud.modify_group("codex_plugins", "work", [])[0])
        self.assertEqual(self.hud.read_sets()["work"]["codex_plugins"], [])

        self.assertNotEqual(self.hud._group_definition_hash(self.hud.read_sets()["work"]), original)
        self.hud._mcp_edit_task_group("work", "codex_plugins", codex_plugins=["plug@mkt"])
        self.assertEqual(self.hud.read_sets()["work"]["codex_plugins"], ["plug@mkt"])
        self.assertEqual(self.hud.cli_groups(["codex-plugins", "work", "null"]), 0)
        self.assertIsNone(self.hud.read_sets()["work"]["codex_plugins"])
        self.assertEqual(self.hud._group_definition_hash(self.hud.read_sets()["work"]), original)
        self.assertFalse(self.hud.modify_group("codex_plugins", "work", ["dup@mkt", "dup@mkt"])[0])
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), self.hud.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_address[1]}/api/group"
                payload = {"project": str(self.project), "action": "codex_plugins", "group": "work", "codex_plugins": []}
                req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req) as response:
                    self.assertTrue(json.load(response)["ok"])
            finally:
                server.shutdown(); thread.join()
        self.assertEqual(self.hud.read_sets()["work"]["codex_plugins"], [])
    def test_preview_lists_confirmed_local_candidates_and_protects_user_off(self):
        # design-A §§1,3 and isol decision: user-off remains off unless that ID is explicitly selected for activation.
        codex = Path(os.environ['CODEX_HOME'])
        def plugin(name, *, remote=False):
            root = codex / 'plugins/cache/mkt' / name
            manifest = root / '1.0.0/.codex-plugin/plugin.json'; manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({'name': name, 'version': '1.0.0'}))
            if remote:
                (root / '.codex-remote-plugin-install.json').write_text('{}')
        for name in ('active', 'off', 'remote', 'cached'):
            plugin(name, remote=name == 'remote')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n'
            '[plugins."active@mkt"]\nenabled=true\n[plugins."off@mkt"]\nenabled=false\n'
            '[plugins."remote@mkt"]\nenabled=true\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({"work": {"skills": [], "plugins": [], "codex_plugins": ["off@mkt"]},
                                                        "none": {"skills": [], "plugins": [], "codex_plugins": None}}))
        preview = self.hud._codex_group_preview(str(self.project), 'work')
        self.assertEqual(preview['trust'], 'trusted')
        self.assertEqual(set(preview['inventory']['supported']), {'active@mkt', 'off@mkt'})
        self.assertEqual(set(preview['inventory']['unsupported']), {'remote@mkt', 'cached@mkt'})
        self.assertEqual(preview['protected'], ['off@mkt'])
        self.assertNotIn(json.dumps(['plugins', 'off@mkt', 'enabled']), preview['plan']['desired'])
        self.assertEqual(preview['plan']['desired'][json.dumps(['plugins', 'active@mkt', 'enabled'])], False)
        approved = self.hud._codex_group_preview(str(self.project), 'work', ['off@mkt'])
        self.assertTrue(approved['plan']['desired'][json.dumps(['plugins', 'off@mkt', 'enabled'])])
        manifest = codex / 'plugins/cache/mkt/off/1.0.0/.codex-plugin/plugin.json'
        manifest.write_text('{"name":"renamed","version":"1.0.0"}')
        self.assertNotEqual(preview['fingerprint'], self.hud._codex_group_preview(str(self.project), 'work')['fingerprint'])
        unmanaged = self.hud._codex_group_preview(str(self.project), 'none')
        self.assertIsNone(unmanaged['selection'])
        self.assertFalse(unmanaged['plan']['desired'])

    def test_builtin_group_selection_and_project_trust_are_reported(self):
        # remeasure-A3: bundled=false hides all builtins only in a trusted project.
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'; builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({"hide": {"skills": [], "plugins": []},
            "keep": {"skills": ["builtin"], "sources": {"builtin": str(builtin.parent)}, "plugins": []}}))
        hidden = self.hud._codex_group_preview(str(self.project), 'hide')
        key = json.dumps(['skills', 'bundled', 'enabled'])
        self.assertIs(hidden['plan']['desired'][key], False)
        keep = self.hud._codex_group_preview(str(self.project), 'keep')
        self.assertNotIn(key, keep['plan']['desired'])
        self.assertEqual(keep['builtin']['selected'], ['builtin'])
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n[skills.bundled]\nenabled=false\n')
        already_off = self.hud._codex_group_preview(str(self.project), 'hide')
        self.assertNotIn(key, already_off['plan']['desired'])
        self.assertTrue(already_off['builtin']['user_disabled'])
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="untrusted"\n')
        self.assertEqual(self.hud._codex_group_preview(str(self.project), 'hide')['trust'], 'untrusted')

    def test_plan_blocks_wrong_section_types_without_writing(self):
        # design-A §2: invalid settings types stop before changing the file.
        self.config.parent.mkdir()
        key = json.dumps(['skills', 'bundled', 'enabled'])
        for invalid in ('plugins = []\n', '[skills]\nbundled = "off"\n', '[plugins."a@m"]\nenabled = "no"\n'):
            with self.subTest(invalid=invalid):
                self.config.write_text(invalid)
                plan = self.hud._codex_toml_plan(str(self.project), {key: False})
                self.assertTrue(plan['files'][0]['blocked'])
                self.assertFalse(self.hud._agy_exclude_apply(plan, approved=True)[0])
                self.assertEqual(self.config.read_text(), invalid)



if __name__ == "__main__":
    unittest.main()
