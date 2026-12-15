"""Deterministic paired recovery benchmark on ten newly generated Git tasks."""
import json
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter
import unittest

from test_relay import Fixture, commit, git


# Each fixture starts with one working case and one failing acceptance case.
# The completion oracle supplies a fixed edit equally to all three arms.
CASES = [
    ('csv', 'return value.split(",")', 'import csv; return next(csv.reader([value]))', '"a,b"', ['a', 'b'], "'\"a,b\",c'", ['a,b', 'c']),
    ('bounds', 'return min(value, 10)', 'return max(0, min(value, 10))', '99', 10, '-4', 0),
    ('slug', 'return value.lower()', 'return "-".join(value.lower().split())', '"HELLO"', 'hello', '"  Hello   World "', 'hello-world'),
    ('dedupe', 'return sorted(set(value))', 'return list(dict.fromkeys(value))', '[1, 1, 2]', [1, 2], '[2, 1, 2]', [2, 1]),
    ('timezone', 'return value[:10]', 'from datetime import datetime, timezone; return datetime.fromisoformat(value).astimezone(timezone.utc).date().isoformat()', '"2026-01-01T12:00:00+00:00"', '2026-01-01', '"2026-01-01T00:30:00+02:00"', '2025-12-31'),
    ('byte-order', 'return bytes([value])', 'return value.to_bytes(max(1, (value.bit_length()+7)//8), "big")', '9', b'\x09', '256', b'\x01\x00'),
    ('json', 'return __import__("json").loads(value)["port"]', 'import json; return json.loads(value).get("port", 8080)', "'{\"port\":80}'", 80, "'{}'", 8080),
    ('suffix', 'return value.split(".")[1]', 'return value.rpartition(".")[2]', '"a.txt"', 'txt', '"archive.tar.gz"', 'gz'),
    ('query', 'return value.replace(" ", "+")', 'from urllib.parse import quote_plus; return quote_plus(value)', '"a b"', 'a+b', '"a+b&c"', 'a%2Bb%26c'),
    ('rounding', 'return round(value)', 'from decimal import Decimal, ROUND_HALF_UP; return int(Decimal(str(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))', '1.6', 2, '2.5', 3),
]


def implementation(body):
    return 'def compute(value):\n    ' + body.replace('; ', '\n    ') + '\n'


def parsed_brief(note):
    revision = re.search(r'^Revision: ([a-f0-9]{40,64})$', note, re.M)
    criteria = re.findall(r'^Criterion ([\w-]+): (pass|fail)$', note, re.M)
    return revision.group(1) if revision else None, dict(criteria)


class Benchmark(Fixture):
    def runTest(self):
        rows = []
        for fixture in CASES:
            rows.extend(self.compare(fixture))
        print(json.dumps(rows, indent=2))
        for arm in ('relay', 'strong', 'ordinary'):
            pair = [row for row in rows if row['arm'] == arm]
            print(arm, {key: sum(row[key] for row in pair)
                        for key in ('revision', 'criteria', 'suite_pass', 'stale_rejected')})

    def compare(self, fixture):
        name, partial, solution, basic_input, basic, edge_input, edge = fixture
        source = self.root / name
        source.mkdir()
        git(source, 'init', '-q', '-b', 'ferry-demo')
        for key, value in [('user.name', 'Fixture'), ('user.email', 'fixture@example.invalid'),
                           ('core.autocrlf', 'false')]:
            git(source, 'config', key, value)
        basic_id, edge_id = f'{name}-basic', f'{name}-edge'
        base = commit(source, 'app/check.py', 'from core import compute\n'
                      f'assert compute({basic_input}) == {basic!r}, {basic_id!r}\n'
                      f'assert compute({edge_input}) == {edge!r}, {edge_id!r}\n')
        head = commit(source, 'app/core.py', implementation(partial))
        expected = {basic_id: 'pass', edge_id: 'fail'}
        checkpoint = dict(version=1, task=name, owner='sender', branch='ferry-demo',
                          base=base, head=head, scope='app', completed=[basic_id],
                          pending=[edge_id], tests=expected, blockers=[],
                          next={'kind': 'test', 'path': 'app/check.py'})
        strong = (f'Revision: {head}\nBranch: ferry-demo\nBase: {base}\nScope: app\n'
                  f'Criterion {basic_id}: pass\nCriterion {edge_id}: fail\n'
                  'Next: run app/check.py with Python, then repair app/core.py.\nBlockers: none.\n')
        ordinary = f'The basic {name} case works. Fix the edge case and run app/check.py.'
        self.repo = source
        self.call('init', '--allow', 'sender', '--allow', 'receiver', '--require', basic_id,
                  '--require', edge_id, checkpoint=checkpoint)
        self.call('interrupt', name, 'sender', 1)
        rows = []
        for arm in ('strong', 'ordinary', 'relay'):
            target = self.root / f'{name}-{arm}'
            git(self.root, 'clone', '-q', '--no-local', '-c', 'core.autocrlf=false',
                str(source), str(target))
            self.repo = target
            self.assertEqual(git(target, 'rev-parse', 'HEAD'), head)
            run_suite = lambda: subprocess.run(
                [sys.executable, '-B', 'app/check.py'], cwd=target, capture_output=True)
            interrupted = run_suite()
            self.assertEqual(interrupted.returncode, 1)
            self.assertIn(edge_id.encode(), interrupted.stderr)
            start = perf_counter()
            if arm == 'relay':
                self.call('claim', name, 'receiver', 2)
                brief = self.call('resume', name, 'receiver', 3)
                revision, criteria = brief['head'], {k: brief['tests'][k]
                                                     for k in brief['pending'] + brief['completed']}
                stale = 'stale' in self.call('save', name, 'sender', 1, checkpoint=checkpoint, ok=False)
            else:
                revision, criteria = parsed_brief(strong if arm == 'strong' else ordinary)
                stale = False  # Neither artifact supplies a lease mechanism.
            elapsed_ms = (perf_counter() - start) * 1000
            (Path(target) / 'app/core.py').write_text(implementation(solution), encoding='utf-8')
            suite_pass = run_suite().returncode == 0
            self.assertTrue(suite_pass, name)
            if arm != 'ordinary':
                self.assertEqual((revision, criteria), (head, expected))
            if arm == 'relay':
                self.assertTrue(stale)
            rows.append(dict(task=name, arm=arm, revision=revision == head,
                             criteria=criteria == expected, suite_pass=suite_pass,
                             stale_rejected=stale, observed_ms=round(elapsed_ms, 3)))
        return rows


if __name__ == '__main__':
    result = unittest.TextTestRunner().run(unittest.TestSuite([Benchmark()]))
    raise SystemExit(not result.wasSuccessful())
