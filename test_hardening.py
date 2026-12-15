import unittest

import test_relay

from test_relay import git


class Hardening(unittest.TestCase):
    setUp = test_relay.Fixture.setUp
    call = test_relay.Fixture.call
    argv = test_relay.Fixture.argv
    setup_queue = test_relay.Fixture.setup_queue

    def test_assume_unchanged_cannot_hide_dirty_file(self):
        git(self.repo, 'update-index', '--assume-unchanged', 'app/core.py')
        (self.repo / 'app/core.py').write_text('dirty\n')
        self.assertIn('index', self.call('validate', checkpoint=self.payload, ok=False))

    def test_skip_worktree_is_rejected(self):
        git(self.repo, 'update-index', '--skip-worktree', 'app/core.py')
        self.assertIn('index', self.call('validate', checkpoint=self.payload, ok=False))

    def test_configured_external_filter_is_rejected(self):
        git(self.repo, 'config', 'filter.custom.clean', 'exit 1')
        self.assertIn('filter', self.call('validate', checkpoint=self.payload, ok=False))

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
        from test_relay import commit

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
