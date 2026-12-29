"""TOML patch outcomes; expectations from design-A §§1–2 and remeasure-A3."""
import importlib.util
import hashlib
import io
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import re
import shutil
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

    def test_group_preview_summary_is_read_only_and_uses_plan(self):
        # User request: summary reflects the same plan without changing files or records.
        home = Path(os.environ['HOME'])
        for name in ('keep', 'other'):
            skill = home / '.agents/skills' / name / 'SKILL.md'
            skill.parent.mkdir(parents=True)
            skill.write_text(f'---\nname: {name}\ndescription: test\n---\nbody\n')
        source = home / '.agents/skills/keep'
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': ['keep'], 'sources': {'keep': str(source)}, 'plugins': []}}))
        before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (home / '.agents').rglob('*') if p.is_file()}
        preview = self.hud._agy_group_preview(str(self.project), 'work')
        summary = self.hud._group_preview_summary(preview)
        self.assertEqual(summary['claude']['skills'], 1)
        self.assertTrue(summary['codex']['command_required'])
        self.assertEqual(summary['agy']['files'], ['.agents/skills.json'])
        self.assertEqual(summary['agy']['names'], ['other'])
        self.assertEqual(before, {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (home / '.agents').rglob('*') if p.is_file()})
        self.assertFalse((self.project / '.agents/skills.json').exists())
        self.assertFalse(Path(self.hud.SETS_FILE + '.restore').exists())
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': ['keep'], 'excluded': ['keep'], 'sources': {'keep': str(source)}, 'plugins': []}}))
        self.assertEqual(self.hud._group_preview_summary(self.hud._agy_group_preview(str(self.project), 'work'))['claude']['skills'], 0)

    def test_reapply_summary_matches_visible_changes(self):
        # A3 follow-up: already applied files do not appear as changes.
        home = Path(os.environ['HOME'])
        for name in ('keep', 'other'):
            skill = home / '.agents/skills' / name / 'SKILL.md'
            skill.parent.mkdir(parents=True)
            skill.write_text(f'---\nname: {name}\ndescription: test\n---\nbody\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': ['keep'], 'sources': {'keep': str(home / '.agents/skills/keep')}, 'plugins': []}}))
        self.hud.set_link_dirs(str(self.project), ['.claude/skills', '.agents/skills'])
        plan = self.hud._agy_group_preview(str(self.project), 'work')
        ok, err = self.hud.assign_set_approved('work', str(self.project), plan['fingerprint'], [])
        self.assertTrue(ok, err)
        preview = self.hud._agy_group_preview(str(self.project), 'work')
        public = self.hud._agy_public_preview(preview, summary=True)
        self.assertEqual(public['summary']['agy']['files'], [])
        self.assertIs(public['summary']['claude']['settings_change'], False)

    def test_group_preview_summary_marks_tracked_file(self):
        # A tracked file that will change is identified for per-file approval.
        skill = Path(os.environ['HOME']) / '.agents/skills/other/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('---\nname: other\ndescription: test\n---\nbody\n')
        config = self.project / '.agents/skills.json'
        config.parent.mkdir()
        config.write_text('{}\n')
        subprocess.run(['git', '-C', str(self.project), 'add', '.agents/skills.json'], check=True)
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        summary = self.hud._group_preview_summary(self.hud._agy_group_preview(str(self.project), 'work'))
        self.assertEqual(summary['tracked_files'], ['.agents/skills.json'])

    def test_group_preview_summary_http_does_not_write(self):
        # User request: the real preview endpoint leaves project and recovery bytes untouched.
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        roots = [self.project, Path(os.environ['AGENT_HUD_HOME'])]
        def hashes():
            return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for root in roots for p in root.rglob('*') if p.is_file()}
        before = hashes()
        with socketserver.ThreadingTCPServer(('127.0.0.1', 0), self.hud.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            try:
                url = f'http://127.0.0.1:{server.server_address[1]}/api/agy-preview'
                req = urllib.request.Request(url, data=json.dumps({'project': str(self.project), 'group': 'work'}).encode(), headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(req) as response:
                    summary = json.load(response)['preview']['summary']
            finally:
                server.shutdown(); thread.join()
        self.assertEqual(summary['claude']['skills'], 0)
        self.assertEqual(summary['agy']['files'], [])
        self.assertEqual(hashes(), before)

    def test_group_preview_summary_claude_only_and_codex_config(self):
        # User request: no changes are explicit; bundled=false reports one Codex key.
        home = Path(os.environ['HOME'])
        skill = home / '.claude/skills/keep/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('---\nname: keep\ndescription: test\n---\nbody\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': ['keep'], 'sources': {'keep': str(skill.parent)}, 'plugins': []}}))
        only = self.hud._group_preview_summary(self.hud._agy_group_preview(str(self.project), 'work'))
        self.assertEqual(only['claude']['skills'], 1)
        self.assertFalse(only['codex']['changed'])
        self.assertFalse(only['codex']['command_required'])
        self.assertEqual(only['agy']['files'], [])
        bundled = Path(os.environ['CODEX_HOME']) / 'skills/.system/builtin/SKILL.md'
        bundled.parent.mkdir(parents=True)
        bundled.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        summary = self.hud._group_preview_summary(self.hud._agy_group_preview(str(self.project), 'work'))
        self.assertTrue(summary['codex']['changed'])
        self.assertEqual(summary['codex']['keys'], 1)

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

    def test_r3_reapply_keeps_user_comment_when_releasing(self):
        # R3: user formatting changes between applications survive release.
        self.config.parent.mkdir()
        self.config.write_text('[plugins."plug@mkt"]\nenabled=true\n')
        key = json.dumps(['plugins', 'plug@mkt', 'enabled'])
        other = json.dumps(['skills', 'bundled', 'enabled'])
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {key: False}), approved=True)[0])
        self.config.write_text(self.config.read_text() + '# user comment\n')
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {key: False, other: False}), approved=True)[0])
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {}), approved=True)[0])
        self.assertIn('# user comment', self.config.read_text())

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
        def fail_agy(path, *args, **kwargs):
            if str(path).endswith('.agents/skills.json'):
                raise OSError('injected agy write failure')
            return original(path, *args, **kwargs)
        with patch.object(self.hud, '_replace_text', side_effect=fail_agy):
            ok, error = self.hud._group_apply_agent_plans([agy, codex], [], 'approved', 'work')
        self.assertFalse(ok)
        self.assertIn('injected agy', error)
        self.assertFalse((self.project / '.agents/skills.json').exists())
        self.assertFalse(self.config.exists())
        self.assertNotIn('agy_pending', self.hud._agy_restore_read().get(project, {}))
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

    def test_approved_group_applies_and_releases_gy_and_codex_together(self):
        # isol 3b decision and design-A §§3,5: approved group writes both and OFF restores both.
        home = Path(os.environ['HOME'])
        outside = home / '.agents/skills/outside/SKILL.md'
        outside.parent.mkdir(parents=True)
        outside.write_text('---\nname: outside\ndescription: test\n---\nbody\n')
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        preview = self.hud._agy_group_preview(str(self.project), 'work')
        public = self.hud._agy_public_preview(preview)
        self.assertIn('.codex/config.toml', [item['path'] for item in public['plan']['files']])
        ok, error = self.hud.assign_set_approved('work', str(self.project), preview['fingerprint'], [])
        self.assertTrue(ok, error)
        agy = self.project / '.agents/skills.json'
        self.assertEqual(json.loads(agy.read_text())['exclude'], ['outside'])
        self.assertFalse(tomllib.loads(self.config.read_text())['skills']['bundled']['enabled'])
        preview = self.hud._agy_group_preview(str(self.project), '')
        ok, error = self.hud.assign_set_approved('', str(self.project), preview['fingerprint'], [])
        self.assertTrue(ok, error)
        self.assertFalse(agy.exists())
        self.assertFalse(self.config.exists())

    def test_codex_group_transition_restores_previously_disabled_bundled(self):
        # design-A §§1,5: switching to a group needing a builtin removes only HUD's prior setting.
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'first': {'skills': [], 'plugins': []},
            'second': {'skills': ['builtin'], 'sources': {'builtin': str(builtin.parent)}, 'plugins': []}}))
        first = self.hud._agy_group_preview(str(self.project), 'first')
        ok, error = self.hud.assign_set_approved('first', str(self.project), first['fingerprint'], [])
        self.assertTrue(ok, error)
        self.assertFalse(tomllib.loads(self.config.read_text())['skills']['bundled']['enabled'])
        second = self.hud._agy_group_preview(str(self.project), 'second')
        ok, error = self.hud.assign_set_approved('second', str(self.project), second['fingerprint'], [])
        self.assertTrue(ok, error)
        self.assertFalse(self.config.exists())
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], 'second')

    def test_group_claude_failure_restores_both_and_prior_assignment(self):
        # isol 3b and D2: Claude failure reverses this attempt and preserves the previous assignment.
        home = Path(os.environ['HOME'])
        outside = home / '.agents/skills/outside/SKILL.md'
        outside.parent.mkdir(parents=True)
        outside.write_text('---\nname: outside\ndescription: test\n---\nbody\n')
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'old': {'skills': [], 'plugins': []}, 'work': {'skills': [], 'plugins': []}}))
        self.assertTrue(self.hud.assign_set('old', str(self.project))[0])
        preview = self.hud._agy_group_preview(str(self.project), 'work')
        with patch.object(self.hud, '_assign_set', return_value=(False, 'injected Claude failure')):
            ok, error = self.hud.assign_set_approved('work', str(self.project), preview['fingerprint'], [])
        self.assertFalse(ok)
        self.assertIn('injected Claude failure', error)
        self.assertFalse((self.project / '.agents/skills.json').exists())
        self.assertFalse(self.config.exists())
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], 'old')

    def test_group_postwrite_verification_failure_rolls_back_both_and_claude(self):
        # D2: a failed final verification rolls back Claude assignment and both settings files.
        outside = Path(os.environ['HOME']) / '.agents/skills/outside/SKILL.md'
        outside.parent.mkdir(parents=True)
        outside.write_text('---\nname: outside\ndescription: test\n---\nbody\n')
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'old': {'skills': [], 'plugins': []}, 'work': {'skills': [], 'plugins': []}}))
        self.assertTrue(self.hud.assign_set('old', str(self.project))[0])
        preview = self.hud._agy_group_preview(str(self.project), 'work')
        with patch.object(self.hud, '_agy_verify_group', return_value='injected verification failure'):
            ok, error = self.hud.assign_set_approved('work', str(self.project), preview['fingerprint'], [])
        self.assertFalse(ok)
        self.assertIn('injected verification failure', error)
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], 'old')
        self.assertFalse((self.project / '.agents/skills.json').exists())
        self.assertFalse(self.config.exists())

    def test_r6_preview_reports_parent_config_without_writing(self):
        # R6 minimum: warn that inherited settings were not evaluated.
        child = self.project / 'child'
        child.mkdir()
        self.config.parent.mkdir()
        self.config.write_text('[skills.bundled]\nenabled=false\n')
        before = self.config.read_bytes()
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        preview = self.hud._codex_group_preview(str(child), 'work')
        self.assertEqual(preview['ancestor_configs'], [str(self.config)])
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse((child / '.codex/config.toml').exists())

    def test_r5_worktree_inherits_main_repository_trust(self):
        # R5: Codex trusts linked worktrees when their main repository is trusted.
        subprocess.run(['git', '-C', str(self.project), 'config', 'user.name', 'Test'], check=True)
        subprocess.run(['git', '-C', str(self.project), 'config', 'user.email', 'test@example.invalid'], check=True)
        (self.project / 'README').write_text('base\n')
        subprocess.run(['git', '-C', str(self.project), 'add', 'README'], check=True)
        subprocess.run(['git', '-C', str(self.project), 'commit', '-qm', 'base'], check=True)
        worktree = self.project.parent / 'worktree'
        subprocess.run(['git', '-C', str(self.project), 'worktree', 'add', '--detach', str(worktree)], check=True, capture_output=True)
        codex = Path(os.environ['CODEX_HOME'])
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        skill = codex / 'skills/.system/builtin/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        config = worktree / '.codex/config.toml'
        config.parent.mkdir()
        config.write_text('[skills.bundled]\nenabled=false\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        self.assertEqual(self.hud._codex_group_preview(str(worktree), 'work')['trust'], 'trusted')
        self.assertNotIn('builtin', self.hud._skill_root_index(str(worktree)))
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n[projects."{worktree}"]\ntrust_level="untrusted"\n')
        self.assertEqual(self.hud._codex_group_preview(str(worktree), 'work')['trust'], 'untrusted')
        self.assertIn('builtin', self.hud._skill_root_index(str(worktree)))

    def test_r4_project_plugin_settings_change_skill_inventory_and_command(self):
        # R4 / remeasure-A3: trusted project plugin settings override user settings.
        codex = Path(os.environ['CODEX_HOME'])
        for name in ('on', 'off'):
            skill = codex / f'plugins/cache/mkt/{name}/1/skills/{name}-skill/SKILL.md'
            skill.parent.mkdir(parents=True)
            skill.write_text(f'---\nname: {name}-skill\ndescription: test\n---\nbody\n')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n[plugins."on@mkt"]\nenabled=true\n[plugins."off@mkt"]\nenabled=false\n')
        self.config.parent.mkdir()
        self.config.write_text('[plugins."on@mkt"]\nenabled=false\n[plugins."off@mkt"]\nenabled=true\n')
        names = self.hud._skill_root_index(str(self.project))
        self.assertNotIn('on:on-skill', names)
        self.assertIn('off:off-skill', names)
        command = self.hud._codex_command(str(self.project), {'skills': [], 'plugins': []})
        self.assertNotIn('on-skill', command)
        self.assertIn('off-skill', command)
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="untrusted"\n[plugins."on@mkt"]\nenabled=true\n[plugins."off@mkt"]\nenabled=false\n')
        names = self.hud._skill_root_index(str(self.project))
        self.assertIn('on:on-skill', names)
        self.assertNotIn('off:off-skill', names)

    def test_r2_collect_groups_preserves_recovery_after_git_reinit(self):
        # R2/D3: reading after a new checkout identity preserves recovery and file bytes.
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        self.assertTrue(self.hud.assign_set('work', str(self.project))[0])
        key = json.dumps(['skills', 'bundled', 'enabled'])
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(self.project), {key: False}), approved=True)[0])
        before = self.config.read_bytes()
        old_id = self.hud._gitdir_id(str(self.project / '.git'))
        shutil.rmtree(self.project / '.git')
        subprocess.run(['git', '-C', str(self.project), 'init', '-q'], check=True)
        if self.hud._gitdir_id(str(self.project / '.git')) == old_id:
            # 생성 시각이 없는 파일 시스템(Linux 등)에서 같은 inode 를 다시 받으면 새 체크아웃을 가려낼 수 없다
            self.skipTest('SKIP: 이 파일 시스템에서는 다시 만든 .git 을 가려낼 수 없음 (생성 시각 없음, 같은 inode)')
        self.hud.collect_groups({'project_dir': str(self.project)})
        self.assertEqual(self.config.read_bytes(), before)
        self.assertIn('.codex/config.toml', self.hud._agy_recovery_public(str(self.project))['paths'])

    def test_codex_checkout_identity_change_has_approved_ownership_recovery(self):
        # D3/D11: review and file approval relinquish old ownership without changing the file.
        project = self.project.parent / 'non-git'
        project.mkdir()
        key = json.dumps(['skills', 'bundled', 'enabled'])
        self.assertTrue(self.hud._agy_exclude_apply(self.hud._codex_toml_plan(str(project), {key: False}), approved=True)[0])
        config = project / '.codex/config.toml'
        before = config.read_bytes()
        subprocess.run(['git', '-C', str(project), 'init', '-q'], check=True)
        recovery = self.hud._agy_recovery_public(str(project))
        self.assertEqual(recovery['paths'], ['.codex/config.toml'])
        self.assertFalse(self.hud.assign_set_approved('', str(project), recovery['fingerprint'], [])[0])
        ok, error = self.hud.assign_set_approved('', str(project), recovery['fingerprint'], recovery['paths'])
        self.assertFalse(ok)
        self.assertIn('preview again', error)
        self.assertEqual(config.read_bytes(), before)
        self.assertFalse(self.hud._agy_restore_read().get(str(project), {}).get('codex'))

    def test_pending_identity_change_recovers_only_after_all_file_approvals(self):
        # isol 3b and D3/D11: changed checkout identity requires a reviewed recovery for both files.
        project = self.project.parent / 'pending-non-git'
        project.mkdir()
        agy = self.hud._agy_exclude_plan(str(project), {'skills': [], 'agy_plugins': None},
                                         {'skills': ['outside'], 'plugins': []}, kinds=['skills'])
        codex = self.hud._codex_toml_plan(str(project), {json.dumps(['skills', 'bundled', 'enabled']): False})
        self.assertTrue(self.hud._group_apply_agent_plans([agy, codex], [], 'approved', 'work')[0])
        a, c = project / '.agents/skills.json', project / '.codex/config.toml'
        before = (a.read_bytes(), c.read_bytes())
        subprocess.run(['git', '-C', str(project), 'init', '-q'], check=True)
        recovery = self.hud._agy_recovery_public(str(project))
        self.assertTrue(recovery['pending_release'])
        self.assertEqual(set(recovery['paths']), {'.agents/skills.json', '.codex/config.toml'})
        self.assertFalse(self.hud.assign_set_approved('work', str(project), recovery['fingerprint'], ['.agents/skills.json'])[0])
        self.assertIn('agy_pending', self.hud._agy_restore_read()[str(project)])
        ok, error = self.hud.assign_set_approved('work', str(project), recovery['fingerprint'], recovery['paths'])
        self.assertFalse(ok)
        self.assertIn('preview again', error)
        self.assertEqual((a.read_bytes(), c.read_bytes()), before)
        self.assertNotIn('agy_pending', self.hud._agy_restore_read().get(str(project), {}))

    def test_broken_settings_do_not_block_claude_group(self):
        # D4: invalid agy/Codex files stay unchanged and Claude still applies.
        agy = self.project / '.agents/skills.json'
        agy.parent.mkdir()
        agy.write_text('{broken\n')
        self.config.parent.mkdir()
        self.config.write_text('[broken\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': ['ghost@mkt']}}))
        preview = self.hud._agy_group_preview(str(self.project), 'work')
        ok, error = self.hud.assign_set_approved('work', str(self.project), preview['fingerprint'], [])
        self.assertTrue(ok, error)
        self.assertEqual(agy.read_text(), '{broken\n')
        self.assertEqual(self.config.read_text(), '[broken\n')
        self.assertEqual(json.loads(Path(self.hud.SETS_FILE).read_text())[str(self.project)], 'work')
        self.assertIn('not applied', error)

    def test_tracked_codex_file_requires_approval_for_group(self):
        # design-A §3 and D11: team files never change without separate path approval.
        self.config.parent.mkdir()
        self.config.write_text('# user\n')
        subprocess.run(['git', '-C', str(self.project), 'add', '.codex/config.toml'], check=True)
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        preview = self.hud._agy_group_preview(str(self.project), 'work')
        self.assertFalse(self.hud.assign_set_approved('work', str(self.project), preview['fingerprint'], [])[0])
        self.assertEqual(self.config.read_text(), '# user\n')
        ok, error = self.hud.assign_set_approved('work', str(self.project), preview['fingerprint'], ['.codex/config.toml'])
        self.assertTrue(ok, error)
        self.assertFalse(tomllib.loads(self.config.read_text())['skills']['bundled']['enabled'])

    def test_codex_source_change_after_agy_write_requires_new_preview(self):
        # design-A §3: changes after preview are detected before Codex writes, then agy is reversed.
        outside = Path(os.environ['HOME']) / '.agents/skills/outside/SKILL.md'
        outside.parent.mkdir(parents=True)
        outside.write_text('---\nname: outside\ndescription: test\n---\nbody\n')
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        config = codex / 'config.toml'
        config.write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        preview = self.hud._agy_group_preview(str(self.project), 'work')
        original = self.hud._replace_text
        def change_source(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if str(path).endswith('.agents/skills.json'):
                config.write_text(config.read_text() + '\n# changed by user\n')
            return result
        with patch.object(self.hud, '_replace_text', side_effect=change_source):
            ok, error = self.hud.assign_set_approved('work', str(self.project), preview['fingerprint'], [])
        self.assertFalse(ok)
        self.assertIn('preview again', error)
        self.assertFalse((self.project / '.agents/skills.json').exists())
        self.assertFalse(self.config.exists())
        self.assertIn('# changed by user', config.read_text())

    def test_unapproved_api_cli_mcp_and_auto_leave_codex_file_alone(self):
        # design-A §3 and D10: existing entry points never approve Codex on the user's behalf.
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        response = self.hud._mcp_set_active_task_group(str(self.project), 'work')
        self.assertTrue(response['ok'], response)
        self.assertIn('.codex/config.toml', [item['path'] for item in response['agy_preview']['plan']['files']])
        self.assertFalse(self.config.exists())
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(self.hud.cli_apply('work', str(self.project)), 0)
        self.assertIn('.codex/config.toml', output.getvalue())
        self.assertFalse(self.config.exists())
        with socketserver.ThreadingTCPServer(('127.0.0.1', 0), self.hud.Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f'http://127.0.0.1:{server.server_address[1]}/api/activate'
                request = urllib.request.Request(url, data=json.dumps({'project': str(self.project), 'group': 'work'}).encode(),
                                                 headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(request) as reply:
                    self.assertTrue(json.load(reply)['ok'])
            finally:
                server.shutdown()
                worker.join()
        self.assertFalse(self.config.exists())
        # Run an enabled automatic policy against a newly created worktree.
        git = ['git', '-C', str(self.project)]
        subprocess.run(git + ['-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                              'commit', '--allow-empty', '-qm', 'base'], check=True)
        source = Path(os.environ['HOME']) / '.claude/skills/sample'
        source.mkdir(parents=True)
        (source / 'SKILL.md').write_text('---\nname: sample\ndescription: test\n---\n')
        config = {'skills': [{'name': 'sample', 'source': str(source)}], 'dirs': ['.agents/skills']}
        with patch.object(self.hud, 'skill_sources', return_value={'sample': str(source)}):
            self.assertTrue(self.hud.set_worktree_policy(str(self.project), config, True)['ok'])
            other = self.project.parent / 'auto-worktree'
            subprocess.run(git + ['worktree', 'add', '--detach', str(other)], check=True, capture_output=True)
            self.hud.auto_apply_worktrees_once()
        self.assertTrue((other / '.agents/skills/sample/SKILL.md').exists())
        self.assertFalse(self.config.exists())
        self.assertFalse((other / '.codex/config.toml').exists())

    def test_repo_codex_success_is_kept_if_another_checkout_fails(self):
        # design-A §4: one stale checkout does not roll back another successful checkout.
        git = ['git', '-C', str(self.project)]
        subprocess.run(git + ['config', 'user.name', 'Test'], check=True)
        subprocess.run(git + ['config', 'user.email', 'test@example.invalid'], check=True)
        (self.project / 'README').write_text('base\n')
        subprocess.run(git + ['add', 'README'], check=True)
        subprocess.run(git + ['commit', '-qm', 'base'], check=True)
        other = self.project.parent / 'other'
        subprocess.run(git + ['worktree', 'add', '--detach', str(other)], check=True, capture_output=True)
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n[projects."{other}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': []}}))
        first = self.hud._agy_group_preview(str(self.project), 'work')
        approvals = {str(self.project): {'project': str(self.project), 'fingerprint': first['fingerprint'], 'files': []},
                     str(other): {'project': str(other), 'fingerprint': 'stale', 'files': []}}
        result = self.hud.assign_set_repo('work', str(self.project), agy_approvals=approvals)
        self.assertTrue(result['results'][str(self.project)]['ok'], result)
        self.assertFalse(result['results'][str(other)]['ok'], result)
        self.assertFalse(tomllib.loads(self.config.read_text())['skills']['bundled']['enabled'])
        self.assertFalse((other / '.codex/config.toml').exists())

    def test_user_off_requires_explicit_selection_and_new_preview(self):
        # isol decision, design-A §§1,3: user-off is protected unless this item is explicitly reviewed.
        codex = Path(os.environ['CODEX_HOME'])
        manifest = codex / 'plugins/cache/mkt/plug/1/.codex-plugin/plugin.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"name":"plug"}')
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n[plugins."plug@mkt"]\nenabled=false\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': [], 'codex_plugins': ['plug@mkt']}}))
        base = self.hud._agy_group_preview(str(self.project), 'work')
        self.assertEqual(base['codex']['protected'], ['plug@mkt'])
        self.assertEqual(self.hud._codex_group_cells(str(self.project), 'work', self.hud.read_sets()['work'])[0]['plugin'], 'approval')
        reviewed = self.hud._agy_group_preview(str(self.project), 'work', ['plug@mkt'])
        self.assertNotEqual(base['fingerprint'], reviewed['fingerprint'])
        self.assertFalse(self.hud.assign_set_approved('work', str(self.project), base['fingerprint'], [], ['plug@mkt'])[0])
        self.assertFalse(self.config.exists())
        ok, error = self.hud.assign_set_approved('work', str(self.project), reviewed['fingerprint'], [], ['plug@mkt'])
        self.assertTrue(ok, error)
        self.assertTrue(tomllib.loads(self.config.read_text())['plugins']['plug@mkt']['enabled'])
        again = self.hud._agy_group_preview(str(self.project), 'work')
        self.assertTrue(again['codex']['plan']['files'][0]['approval_required'])
        self.assertEqual(self.hud._codex_group_cells(str(self.project), 'work', self.hud.read_sets()['work'])[0]['plugin'], 'approval')
        off = self.hud._agy_group_preview(str(self.project), '')
        self.assertTrue(self.hud.assign_set_approved('', str(self.project), off['fingerprint'], [])[0])
        self.assertFalse(self.config.exists())
        self.assertFalse(tomllib.loads((codex / 'config.toml').read_text())['plugins']['plug@mkt']['enabled'])

    def test_http_user_off_checkbox_plan_is_bound_to_file_approval(self):
        # isol decision: only checked plugins may override user false, after per-file approval.
        codex = Path(os.environ['CODEX_HOME'])
        for name in ('plug', 'other'):
            manifest = codex / f'plugins/cache/mkt/{name}/1/.codex-plugin/plugin.json'
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({'name': name}))
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n[plugins."plug@mkt"]\nenabled=false\n[plugins."other@mkt"]\nenabled=false\n')
        self.config.parent.mkdir()
        self.config.write_text('# team\n')
        subprocess.run(['git', '-C', str(self.project), 'add', '.codex/config.toml'], check=True)
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': [], 'codex_plugins': ['plug@mkt', 'other@mkt']}}))
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        with socketserver.ThreadingTCPServer(('127.0.0.1', 0), self.hud.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            def post(route, payload):
                req = urllib.request.Request(f'http://127.0.0.1:{server.server_address[1]}' + route,
                                             data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(req) as response:
                    return json.load(response)
            try:
                args = {'project': str(self.project), 'group': 'work'}
                initial = post('/api/agy-preview', args)['preview']
                self.assertEqual(set(initial['codex']['protected']), {'plug@mkt', 'other@mkt'})
                reviewed = post('/api/agy-preview', {**args, 'codex_enables': {str(self.project): ['plug@mkt']}})['preview']
                item = next(x for x in reviewed['plan']['files'] if x['path'] == '.codex/config.toml')
                self.assertTrue(item['tracked_approval_required'])
                self.assertTrue(any(line.startswith('+') and 'true' in line for line in item['diff']))
                approval = {'project': str(self.project), 'fingerprint': reviewed['fingerprint'], 'files': [], 'codex_enable': ['plug@mkt']}
                self.assertFalse(post('/api/activate', {**args, 'agy_approval': approval})['ok'])
                self.assertEqual(self.config.read_text(), '# team\n')
                approval['files'] = ['.codex/config.toml']
                self.assertTrue(post('/api/activate', {**args, 'agy_approval': approval})['ok'])
                result = tomllib.loads(self.config.read_text())
                self.assertTrue(result['plugins']['plug@mkt']['enabled'])
                self.assertNotIn('other@mkt', result['plugins'])
            finally:
                server.shutdown(); thread.join()

    def test_codex_cells_follow_trust_approval_disk_and_recovery(self):
        # design-A §6: read-only status reflects the effect and HUD ownership.
        codex = Path(os.environ['CODEX_HOME'])
        builtin = codex / 'skills/.system/builtin/SKILL.md'
        builtin.parent.mkdir(parents=True)
        builtin.write_text('---\nname: builtin\ndescription: test\n---\nbody\n')
        user = codex / 'config.toml'
        user.write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': [], 'codex_plugins': []},
                                                       'saved': {'skills': [], 'plugins': [], 'codex_plugins': []}}))
        entry = self.hud.read_sets()['work']
        cell = lambda: self.hud._codex_group_cells(str(self.project), 'work', entry)[0]
        self.assertEqual(cell(), {'bundled': 'approval', 'plugin': 'none'})
        self.assertFalse(self.config.exists())
        user.write_text(f'[projects."{self.project}"]\ntrust_level="untrusted"\n')
        self.assertEqual(cell()['bundled'], 'trust')
        user.write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n')
        preview = self.hud._agy_group_preview(str(self.project), 'work')
        ok, error = self.hud.assign_set_approved('work', str(self.project), preview['fingerprint'], [])
        self.assertTrue(ok, error)
        self.assertEqual(cell()['bundled'], 'auto')
        saved_cells, _ = self.hud._codex_group_cells(str(self.project), 'saved', self.hud.read_sets()['saved'])
        self.assertEqual(saved_cells['bundled'], 'done')  # Same disk result, owned by another active group.
        Path(self.hud.PROJECTS_FILE).write_text(json.dumps({str(self.project): 1}))
        status = self.hud._agent_status_here(str(self.project))
        self.assertEqual(status['cells']['Codex']['bundled'], 'auto')
        self.assertIn('Codex: 내장 스킬 숨김 자동 적용', '\n'.join(self.hud._agent_command_lines(status)))
        self.assertEqual(self.hud._mcp_get_active_task_group(str(self.project))['agent_cells'], status['cells'])
        state = self.hud.build_state(str(self.project))
        card = next(group for panel in state['panels'] if 'groups' in panel for group in panel['groups'] if group['name'] == 'work')
        self.assertEqual(card['cells'], status['cells'])
        self.config.write_text('[skills.bundled]\nenabled=true\n')
        self.assertEqual(cell()['bundled'], 'missing')
        self.config.write_text('[broken\n')
        cells, detail = self.hud._codex_group_cells(str(self.project), 'work', entry)
        self.assertEqual(cells['bundled'], 'missing')
        self.assertIn('.codex/config.toml', detail['blocked'])
        record = self.hud._agy_restore_read()
        record[str(self.project)]['agy_pending'] = {'identity': self.hud._checkout_identity(str(self.project)), 'writes': [], 'previous': {}, 'next': {}}
        self.hud.write_json(self.hud.SETS_FILE + '.restore', record)
        self.assertEqual(cell()['bundled'], 'recovery')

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
        ok, notice = self.hud.assign_set("", str(self.project))
        self.assertTrue(ok)
        self.assertIn('Codex settings remain: .codex/config.toml', notice)  # design-A §3: unapproved OFF keeps the file.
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

    @unittest.skipUnless(shutil.which("codex"), "SKIP: 실제 Codex 측정 (codex 없음)")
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
        # isol 3b: the same observed effect must occur through approved group apply and OFF.
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': [], 'codex_plugins': []}}))
        group = self.hud._agy_group_preview(str(self.project), 'work')
        ok, error = self.hud.assign_set_approved('work', str(self.project), group['fingerprint'], [])
        self.assertTrue(ok, error)
        after_group = names()
        self.assertNotIn('plug:zz-codex-engine', after_group)
        self.assertNotIn('imagegen', after_group)
        off = self.hud._agy_group_preview(str(self.project), '')
        ok, error = self.hud.assign_set_approved('', str(self.project), off['fingerprint'], [])
        self.assertTrue(ok, error)
        after_off = names()
        self.assertIn('plug:zz-codex-engine', after_off)
        self.assertIn('imagegen', after_off)
        # isol decision and remeasure-A3: checked user-off plugin appears, then OFF restores user-off.
        (codex / 'config.toml').write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n[plugins."plug@mkt"]\nenabled=false\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': [], 'codex_plugins': ['plug@mkt']}}))
        self.assertNotIn('plug:zz-codex-engine', names())
        reviewed = self.hud._agy_group_preview(str(self.project), 'work', ['plug@mkt'])
        ok, error = self.hud.assign_set_approved('work', str(self.project), reviewed['fingerprint'], [], ['plug@mkt'])
        self.assertTrue(ok, error)
        self.assertIn('plug:zz-codex-engine', names())
        off = self.hud._agy_group_preview(str(self.project), '')
        ok, error = self.hud.assign_set_approved('', str(self.project), off['fingerprint'], [])
        self.assertTrue(ok, error)
        self.assertNotIn('plug:zz-codex-engine', names())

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
    def test_r1_global_enabled_does_not_create_project_override(self):
        # R1 / isol decision: a user-enabled plugin needs no project true.
        codex = Path(os.environ['CODEX_HOME'])
        manifest = codex / 'plugins/cache/mkt/plug/1/.codex-plugin/plugin.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"name":"plug"}')
        (codex / 'config.toml').write_text('[plugins."plug@mkt"]\nenabled=true\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': [], 'codex_plugins': ['plug@mkt']}}))
        preview = self.hud._codex_group_preview(str(self.project), 'work')
        self.assertNotIn(json.dumps(['plugins', 'plug@mkt', 'enabled']), preview['plan']['desired'])
        self.assertFalse(preview['plan']['files'][0]['approval_required'])

    def test_r1_previously_approved_override_requires_new_approval_after_global_off(self):
        # R1: a later user-off setting is protected even if HUD once wrote true.
        codex = Path(os.environ['CODEX_HOME'])
        manifest = codex / 'plugins/cache/mkt/plug/1/.codex-plugin/plugin.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"name":"plug"}')
        config = codex / 'config.toml'
        config.write_text(f'[projects."{self.project}"]\ntrust_level="trusted"\n[plugins."plug@mkt"]\nenabled=false\n')
        Path(self.hud.MODES_FILE).write_text(json.dumps({'work': {'skills': [], 'plugins': [], 'codex_plugins': ['plug@mkt']}}))
        preview = self.hud._agy_group_preview(str(self.project), 'work', ['plug@mkt'])
        ok, error = self.hud.assign_set_approved('work', str(self.project), preview['fingerprint'], [], ['plug@mkt'])
        self.assertTrue(ok, error)
        again = self.hud._codex_group_preview(str(self.project), 'work')
        self.assertEqual(again['protected'], ['plug@mkt'])
        cells, _ = self.hud._codex_group_cells(str(self.project), 'work', self.hud.read_sets()['work'])
        self.assertEqual(cells['plugin'], 'approval')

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
        group_preview = self.hud._agy_group_preview(str(self.project), 'work')
        self.assertEqual(self.hud._group_preview_summary(group_preview)['codex']['protected'], ['off@mkt'])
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
