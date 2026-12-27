import os
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import test_handoff

from test_handoff import git

# Some sandboxes put a wrapper named git first on PATH that never runs repository-configured
# programs. There the controls below cannot fire, so the
# matching "never runs" checks would pass without proving anything. Skip them instead of failing.
NO_PROGRAMS = ('control did not fire: this Git does not run repository-configured programs, '
               'so this check proves nothing here. Run with the real Git first on PATH.')


class Hardening(unittest.TestCase):
    setUp = test_handoff.Fixture.setUp
    call = test_handoff.Fixture.call
    argv = test_handoff.Fixture.argv
    setup_queue = test_handoff.Fixture.setup_queue

    def test_assume_unchanged_cannot_hide_dirty_file(self):
        git(self.repo, 'update-index', '--assume-unchanged', 'app/core.py')
        (self.repo / 'app/core.py').write_text('dirty\n')
        self.assertIn('index', self.call('validate', checkpoint=self.payload, ok=False))

    def test_skip_worktree_is_rejected(self):
        git(self.repo, 'update-index', '--skip-worktree', 'app/core.py')
        self.assertIn('index', self.call('validate', checkpoint=self.payload, ok=False))

    def test_configured_external_filter_is_rejected(self):
        git(self.repo, 'config', 'filter.custom.clean', 'exit 1')
        self.assertIn('clean/process filters are unsupported', self.call('validate', checkpoint=self.payload, ok=False))

    def arm_filter_sentinel(self, key):
        """Route app/core.py through a filter that records any run, then stat-dirty it."""
        sentinel = self.root / 'filter-ran'
        git(self.repo, 'config', key, f'cat; echo ran >> "{sentinel.as_posix()}"')
        (self.repo / '.git/info').mkdir(exist_ok=True)
        (self.repo / '.git/info/attributes').write_text('app/core.py filter=probe\n')
        core = self.repo / 'app/core.py'
        stat = core.stat()
        os.utime(core, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        return sentinel

    def test_filter_sentinel_detects_a_status_run(self):
        # Control: plain `git status` runs the armed clean filter, so the sentinel is meaningful.
        sentinel = self.arm_filter_sentinel('filter.probe.clean')
        git(self.repo, 'status', '--porcelain')
        if not sentinel.exists():
            self.skipTest(NO_PROGRAMS)

    def test_filter_is_rejected_before_any_filter_runs(self):
        sentinel = self.arm_filter_sentinel('filter.probe.clean')
        self.assertIn('clean/process filters are unsupported', self.call('validate', checkpoint=self.payload, ok=False))
        self.assertFalse(sentinel.exists())

    def test_filter_key_variants_are_rejected(self):
        variants = {
            'mixed case': [('FILTER.probe.CLEAN', 'cat')],
            'mixed case subsection': [('filter.Probe.clean', 'cat')],
            'dotted subsection': [('filter.a.b.process', 'cat')],
            'multiple values': [('filter.probe.clean', 'cat'), ('filter.probe.clean', 'cat')],
        }
        for name, entries in variants.items():
            with self.subTest(name):
                self.setUp()
                for key, value in entries:
                    git(self.repo, 'config', '--add', key, value)
                self.assertIn('clean/process filters are unsupported', self.call('validate', checkpoint=self.payload, ok=False))

    def test_filter_from_included_config_is_rejected(self):
        included = self.root / 'included.gitconfig'
        included.write_text('[filter "probe"]\n\tclean = cat\n')
        git(self.repo, 'config', 'include.path', included.as_posix())
        self.assertIn('clean/process filters are unsupported', self.call('validate', checkpoint=self.payload, ok=False))

    def test_filter_from_worktree_config_is_rejected(self):
        git(self.repo, 'config', 'extensions.worktreeConfig', 'true')
        git(self.repo, 'config', '--worktree', 'filter.probe.process', 'cat')
        self.assertIn('clean/process filters are unsupported', self.call('validate', checkpoint=self.payload, ok=False))

    def test_repo_configured_signature_program_never_runs(self):
        sentinel = self.root / 'gpg-ran'
        program = self.root / 'fake-gpg'
        program.write_text(f'#!/bin/sh\necho ran >> "{sentinel.as_posix()}"\nexit 1\n', newline='\n')
        program.chmod(0o755)
        git(self.repo, 'config', 'log.showSignature', 'true')
        git(self.repo, 'config', 'gpg.program', program.as_posix())
        raw = git(self.repo, 'cat-file', 'commit', 'HEAD')
        header, _, message = raw.partition('\n\n')
        signed = (header + '\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n'
                  ' AAAA\n -----END PGP SIGNATURE-----\n\n' + message + '\n')
        signature_file = self.root / 'signed-commit'
        signature_file.write_text(signed, newline='\n')
        head = git(self.repo, 'hash-object', '-t', 'commit', '-w', str(signature_file))
        git(self.repo, 'update-ref', 'refs/heads/relay-demo', head)
        git(self.repo, 'log', '-1', '--format=%H', head)
        if not sentinel.exists():
            self.skipTest(NO_PROGRAMS)
        sentinel.unlink()
        self.call('validate', checkpoint=dict(self.payload, head=head))
        self.assertFalse(sentinel.exists())

    def test_signing_config_on_unsigned_history_validates_without_running_program(self):
        sentinel = self.root / 'gpg-ran'
        program = self.root / 'fake-gpg'
        program.write_text(f'#!/bin/sh\necho ran >> "{sentinel.as_posix()}"\nexit 1\n', newline='\n')
        program.chmod(0o755)
        git(self.repo, 'config', 'log.showSignature', 'true')
        git(self.repo, 'config', 'gpg.program', program.as_posix())
        config = (self.repo / '.git' / 'config').read_bytes()
        self.assertEqual(self.call('validate', checkpoint=self.payload)['head'], self.payload['head'])
        self.assertFalse(sentinel.exists())
        self.assertEqual((self.repo / '.git' / 'config').read_bytes(), config,
                         'validate must not modify repository configuration')

    def test_git_is_resolved_only_from_trusted_path_entries(self):
        from patchferry import cli
        trusted = Path(shutil.which('git')).parent
        planted = self.root / 'planted'
        planted.mkdir()
        for name in ('git', 'git.exe', 'git.cmd', 'git.bat', 'git.com'):
            (planted / name).write_text('planted\n')
            (planted / name).chmod(0o755)
        inside = self.repo / 'tools'
        inside.mkdir()
        for name in ('git', 'git.exe'):
            (inside / name).write_text('planted\n')
            (inside / name).chmod(0o755)
        link = self.root / 'link-to-planted'
        try:
            link.symlink_to(planted, target_is_directory=True)
            links = [str(link)]
        except OSError:
            links = []
        old_cwd, old_path = os.getcwd(), os.environ.get('PATH', '')
        try:
            os.chdir(planted)
            for entry in ['', '.', 'planted', str(planted), str(inside), str(self.repo), *links]:
                with self.subTest(entry=entry):
                    os.environ['PATH'] = os.pathsep.join([entry, str(trusted)])
                    found = Path(cli.find_git(self.repo, os.getcwd()))
                    self.assertTrue(found.is_absolute())
                    self.assertEqual(found.parent.resolve(), trusted.resolve())
            os.environ['PATH'] = os.pathsep.join(['.', str(planted), str(inside)])
            with self.assertRaises(ValueError):
                cli.find_git(self.repo, os.getcwd())
        finally:
            os.chdir(old_cwd)
            os.environ['PATH'] = old_path

    def test_git_beneath_cwd_but_outside_checkout_is_found(self):
        # Only the checkout is an untrusted subtree; the current directory is untrusted
        # only as itself. Git installed under the cwd (e.g. ~/.local/bin run from ~) works.
        from patchferry import cli
        bin_dir = self.root / 'home' / '.local' / 'bin'
        bin_dir.mkdir(parents=True)
        name = 'git.exe' if os.name == 'nt' else 'git'
        (bin_dir / name).write_text('stand-in\n')
        (bin_dir / name).chmod(0o755)
        old_path = os.environ.get('PATH', '')
        try:
            os.environ['PATH'] = str(bin_dir)
            found = cli.find_git(self.repo, str(self.root / 'home'))
            self.assertEqual(Path(found).resolve(), (bin_dir / name).resolve())
            found = cli.find_git(self.repo, str(self.root))
            self.assertEqual(Path(found).resolve(), (bin_dir / name).resolve())
            with self.assertRaises(ValueError):
                cli.find_git(self.repo, str(bin_dir))
            elsewhere = self.root / 'elsewhere'
            elsewhere.mkdir()
            try:
                (elsewhere / name).symlink_to(bin_dir / name)
            except OSError:
                pass
            else:  # a git elsewhere on PATH that links into the current directory
                os.environ['PATH'] = str(elsewhere)
                with self.assertRaises(ValueError):
                    cli.find_git(self.repo, str(bin_dir))
        finally:
            os.environ['PATH'] = old_path

    def test_validate_from_filesystem_root_finds_git(self):
        anchor = Path(shutil.which('git')).resolve().anchor
        self.json.write_text(json.dumps(self.payload))
        result = subprocess.run([sys.executable, '-B', str(test_handoff.CLI), '--repo', str(self.repo),
                                 'validate', str(self.json)], cwd=anchor, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['head'], self.payload['head'])

    @unittest.skipIf(os.name == 'nt', 'POSIX executable sentinel; Windows is covered by the git.exe probe')
    def test_committed_git_in_checkout_never_runs(self):
        from test_handoff import commit
        sentinel = self.root / 'planted-git-ran'
        planted = self.repo / 'git'
        planted.write_text(f'#!/bin/sh\necho ran >> "{sentinel}"\nexit 1\n', newline='\n')
        planted.chmod(0o755)
        git(self.repo, 'add', '--', 'git')
        git(self.repo, 'commit', '-qm', 'plant git')
        base = git(self.repo, 'rev-parse', 'HEAD')
        head = commit(self.repo, 'app/core.py', 'x = 2\n')
        cp = dict(self.payload, base=base, head=head)
        self.json.write_text(json.dumps(cp))
        real = str(Path(shutil.which('git')).parent)
        sh = shutil.which('sh')  # absolute: the narrowed PATH may not contain sh (macOS: /bin)
        for entry in ('', '.', str(self.repo)):
            with self.subTest(entry=entry):
                env = dict(os.environ, PATH=os.pathsep.join([entry, real]))
                control = subprocess.run([sh, '-c', 'git --version'], cwd=self.repo, env=env,
                                         capture_output=True, text=True)
                self.assertTrue(sentinel.exists(), 'control: plain PATH lookup runs the planted git')
                self.assertNotEqual(control.returncode, 0)
                sentinel.unlink()
                result = subprocess.run([sys.executable, '-B', str(test_handoff.CLI), 'validate',
                                         str(self.json)], cwd=self.repo, env=env,
                                        capture_output=True, text=True)
                self.assertFalse(sentinel.exists())
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)['head'], head)

    def test_ignored_next_file_is_not_a_safe_edit_target(self):
        (self.repo / '.git/info').mkdir(exist_ok=True)
        (self.repo / '.git/info/exclude').write_text('app/generated.py\n')
        (self.repo / 'app/generated.py').write_text('generated\n')
        cp = dict(self.payload, next={'kind': 'edit', 'path': 'app/generated.py'})
        self.assertIn('ignored', self.call('validate', checkpoint=cp, ok=False))

    def test_task_state_discoverable_after_lost_response(self):
        self.setup_queue()
        self.call('interrupt', 'sample-task', 'a', 1)
        state = self.call('inspect', 'sample-task')
        self.assertEqual((state['status'], state['generation']), ('interrupted', 2))

    def test_windows_device_paths_are_rejected_everywhere(self):
        cp = dict(self.payload, next={'kind': 'edit', 'path': 'app/NUL.py'})
        self.assertIn('action', self.call('validate', checkpoint=cp, ok=False))

    def test_duplicate_keys_and_size_limit(self):
        self.json.write_text('{"version": 1, "version": 1}')
        self.assertIn('duplicate', self.call('validate', self.json, ok=False))
        self.json.write_bytes(b' ' * 32769)
        self.assertIn('oversize', self.call('validate', self.json, ok=False))

    def test_tracked_link_is_rejected_in_scope(self):
        from test_handoff import commit

        git(self.repo, 'config', 'core.symlinks', 'false')
        commit(self.repo, 'app/link', '../outside')
        blob = git(self.repo, 'hash-object', 'app/link')
        git(self.repo, 'update-index', '--cacheinfo', f'120000,{blob},app/link')
        git(self.repo, 'commit', '-qm', 'mark symbolic link')
        cp = dict(self.payload, head=git(self.repo, 'rev-parse', 'HEAD'))
        self.assertIn('link', self.call('validate', checkpoint=cp, ok=False))

    def test_edit_target_must_be_a_file_path(self):
        (self.repo / 'app' / 'empty').mkdir()
        for path in ('app/core.py/child.py', 'app/empty'):
            with self.subTest(path=path):
                cp = dict(self.payload, next={'kind': 'edit', 'path': path})
                self.assertIn('action path', self.call('validate', checkpoint=cp, ok=False))
