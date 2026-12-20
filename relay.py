"""PatchFerry validates Git checkpoints and coordinates local task ownership."""
import argparse
import hashlib
from contextlib import closing
from datetime import datetime, timezone
import json
import os
import posixpath
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time

TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", re.ASCII)
# Path segments may also start with "_" (__init__.py, __tests__), never with "." or "-".
SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", re.ASCII)
SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", re.ASCII)
FIELDS = set("version task owner branch base head scope completed tests pending next blockers".split())
LIMIT = 32768
MESSAGE_LIMIT = 2000
DETAIL_ITEMS = 20
WINDOWS_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", re.I)

class Rejected(ValueError):
    """A refusal with a stable message and optional machine-readable details."""
    def __init__(self, reason, details=None):
        super().__init__(reason)
        self.details = details or {}

def need(condition, reason, **details):
    if not condition:
        raise Rejected(reason, details)

def printable(text, limit=MESSAGE_LIMIT):
    # Messages can carry text from checkpoints or Git. Escape anything a terminal would act on
    # (control, format and bidi characters, line breaks) and bound the length.
    text = "".join(c if c.isprintable() else ascii(c)[1:-1] for c in str(text))
    if len(text) > limit:
        text = f"{text[:limit]}... ({len(text) - limit} more characters)"
    return text

def capped(items, limit=DETAIL_ITEMS):
    items = list(items)
    return items[:limit] + [f"and {len(items) - limit} more"] * (len(items) > limit)

def token(s):
    return type(s) is str and TOKEN.fullmatch(s) and ".." not in s

def safe_path(s):
    return type(s) is str and 0 < len(s) <= 240 and all(
        SEGMENT.fullmatch(p) and ".." not in p and not p.endswith(".") and not WINDOWS_DEVICE.fullmatch(p)
        and p.lower() not in {"git", "env", "credentials", "secrets"}
        for p in s.split("/"))

ROOT = "."  # scope for a task whose changes span top-level directories

def beneath(path, scope):
    return safe_path(path) and (scope == ROOT or path.startswith(scope + "/"))

def _canonical(path):
    return os.path.normcase(os.path.realpath(path))

def _within(path, root):
    path, root = _canonical(path), _canonical(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)

def find_git(checkout=None, cwd=None):
    # Resolve Git from absolute PATH entries, following links. A bare "git" would let
    # Windows run git.exe from the current directory, and an empty or relative PATH
    # entry would do the same on POSIX. Skip anything inside the checkout, and the
    # current directory itself (not its subdirectories, which may hold the real Git,
    # e.g. ~/.local/bin run from ~, or anything run from /). PATH and the Git install
    # are otherwise trusted (see SECURITY.md).
    names = ["git"]
    if os.name == "nt":
        names = ["git.exe", "git.com"]
    here = _canonical(cwd) if cwd else None
    def untrusted(path):
        return (checkout and _within(path, checkout)) or (here and _canonical(path) == here)
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or not os.path.isabs(entry) or untrusted(entry):
            continue
        for name in names:
            candidate = os.path.join(entry, name)
            if (os.path.isfile(candidate) and os.access(candidate, os.X_OK)
                    and not untrusted(candidate)
                    and not untrusted(os.path.dirname(os.path.realpath(candidate)))):
                return candidate
    raise ValueError("Git not found in a trusted absolute PATH entry")

def git(repo, *args):
    exe = find_git(repo, os.getcwd())
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1")
    return subprocess.check_output([exe, "--no-pager", "-c", "core.fsmonitor=false",
                                    "-c", "core.ignoreStat=false", "-c", "core.filemode=true",
                                    "-c", "log.showSignature=false",
                                    "-C", str(repo), *args], stderr=subprocess.DEVNULL,
                                   text=True, encoding="utf-8", env=env, timeout=8)

def unique(pairs):
    d = dict(pairs)
    need(len(d) == len(pairs), "invalid JSON: duplicate keys")
    return d

def read_checkpoint(path):
    need(Path(path).is_file(), "checkpoint must be a regular file")
    with open(path,"rb") as f:
        raw = f.read(LIMIT+1)
    need(len(raw) <= LIMIT, "oversize checkpoint")
    try:
        return json.loads(raw, object_pairs_hook=unique)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError("malformed checkpoint JSON") from exc

def validate(cp, repo):
    need(type(cp) is dict, "invalid checkpoint fields or version")
    missing, extra = sorted(FIELDS - cp.keys()), sorted(cp.keys() - FIELDS)
    need(not (missing or extra), "invalid checkpoint fields: " + "; ".join(
         f"{label} {', '.join(keys)}" for label, keys in
         (("missing", missing), ("unexpected", extra)) if keys))
    need(type(cp["version"]) is int and cp["version"] == 1,
         "invalid checkpoint fields or version")
    need(token(cp["task"]) and token(cp["owner"]), "invalid task or owner")
    need(safe_path(cp["branch"]) and cp["branch"].lower() not in {"main","master","head"},
         "invalid or protected branch")
    scope = cp["scope"]
    need(scope == ROOT or safe_path(scope), "invalid scope")
    for key in ("completed","pending","blockers"):
        seq = cp[key]
        need(type(seq) is list and len(seq) <= 100 and all(token(x) for x in seq)
             and len(seq) == len(set(seq)), "invalid criterion or blocker IDs")
    need(not set(cp["pending"]) & set(cp["completed"]), "criterion both done and pending")
    tests = cp["tests"]
    need(type(tests) is dict and 0 < len(tests) <= 100 and all(
         token(k) and type(v) is str and v in {"pass","fail","not_run"} for k,v in tests.items()),
         "invalid or missing test results")
    action = cp["next"]
    if cp["pending"]:
        need(type(action) is dict and action.keys() == {"kind","path"}
             and action["kind"] in ("edit","test") and beneath(action["path"], scope),
             "invalid or out-of-scope action")
        if action["kind"] == "test":
            need(action["path"].endswith(".py"), "invalid test action: expected a Python file")
    else:
        need(action is None, "unexpected action with no pending criteria")
    for key in ("base","head"):
        s = cp[key]
        need(type(s) is str and SHA.fullmatch(s), "invalid exact revision")
        try:
            actual = git(repo,"cat-file","-t",s).strip()
        except subprocess.CalledProcessError:
            raise ValueError(f"missing {key} revision") from None
        need(actual == "commit", f"{key} is not a commit")
    base, head = cp["base"], cp["head"]
    need(Path(git(repo,"rev-parse","--show-toplevel").strip()).resolve() == Path(repo).resolve(),
         "repo must be the checkout root")
    branch = git(repo,"symbolic-ref","--short","HEAD").strip()
    need(branch == cp["branch"], "wrong checked-out branch", expected=cp["branch"], actual=branch)
    actual = git(repo,"rev-parse","HEAD").strip()
    need(actual == head, "stale checkpoint revision", expected=head, actual=actual)
    check_worktree(repo, action)
    ancestor(repo,base,head)
    need(not git(repo,"rev-list","--merges",f"{base}..{head}"), "merge revision not permitted")
    touched = git(repo,"log","--no-show-signature","--format=","--name-only","-z","--no-renames","--no-ext-diff",f"{base}..{head}")
    outside = sorted({p for p in touched.split("\0") if p and not beneath(p,scope)})
    need(not outside, "revision changes outside scope", scope=scope, paths=capped(outside))
    if action and action["kind"] == "test":
        need(git(repo,"ls-tree",head,"--",action["path"]).startswith(
            ("100644 blob ", "100755 blob ")), "test action must point to a tracked regular file")
    for path in git(repo,"ls-tree","-r","-z",head,"--",scope).split("\0"):
        if path:
            need(path.startswith(("100644 blob ","100755 blob ")), "link or special file in scope")
    return cp


def check_worktree(repo, action):
    # Git status can run clean/process filters and trust index flags that hide edits.
    config = git(repo, "config", "--null", "--name-only", "--list").split("\0")
    need(not any(re.fullmatch(r"filter\..+\.(clean|process)", key) for key in config),
         "external Git clean/process filters are unsupported")
    entries = git(repo, "ls-files", "-v", "--stage", "-z").split("\0")
    need(all(entry.startswith(("H 100644 ", "H 100755 ", "H 120000 "))
             for entry in entries if entry), "unsupported Git index flags or entries")
    status = git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    need(not status, "dirty checkout", paths=capped(line[3:] for line in status.splitlines()))
    if action is None:
        return
    path = action["path"]
    target = Path(repo)
    parts = path.split("/")
    for index, part in enumerate(parts, start=1):
        target /= part
        need(not target.is_symlink() and not target.is_junction(), "link in action path")
        if target.exists():
            expected_kind = target.is_file() if index == len(parts) else target.is_dir()
            need(expected_kind, "action path must name a file within directories")
    try:
        git(repo, "check-ignore", "-q", "--", path)
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
    else:
        raise ValueError("action path is ignored by Git")

def ancestor(repo,a,b):
    try:
        git(repo,"merge-base","--is-ancestor",a,b)
    except subprocess.CalledProcessError:
        raise ValueError("head must descend from the checkpoint base") from None

CHECKS_FILE = ".patchferry/checks.json"
MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", re.ASCII)
OUTPUT_LIMIT = 8 * 1024 * 1024
TOTAL_BUDGET = 1800

def policy_commit(repo, cp, ref):
    # The receiver names the revision that holds the trusted checks, for example
    # its own main. Nothing the sender wrote decides it: not the checkpoint's base,
    # and not any commit on the task branch since that base.
    need(type(ref) is str and 0 < len(ref) <= 240 and not ref.startswith("-")
         and ref.strip() == ref, "invalid policy ref")
    need(ref not in {cp["branch"], "HEAD", "@", "FETCH_HEAD", "ORIG_HEAD"}
         and not ref.startswith(("HEAD", "@")), "policy ref must not name the task branch or HEAD")
    try:
        commit = git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").strip()
    except subprocess.CalledProcessError:
        raise ValueError("policy ref not found") from None
    sender = set(git(repo, "rev-list", f"{cp['base']}..{cp['head']}").split())
    reachable = set(git(repo, "rev-list", commit, "--not", cp["base"]).split())
    need(not sender & reachable, "policy ref contains commits from the task branch")
    return commit

def read_checks(repo, commit):
    listing = git(repo, "ls-tree", "-z", "--full-tree", commit, "--", CHECKS_FILE)
    if not listing:
        return {}
    need(listing.startswith("100644 blob "), "checks file must be a regular file")
    blob = listing.split()[2]
    need(int(git(repo, "cat-file", "-s", blob).strip()) <= LIMIT, "oversize checks file")
    raw = git(repo, "cat-file", "blob", blob)
    try:
        spec = json.loads(raw, object_pairs_hook=unique)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("malformed checks file") from exc
    need(type(spec) is dict and spec.keys() == {"version", "checks"} and spec["version"] == 1
         and type(spec["checks"]) is dict and len(spec["checks"]) <= 100, "invalid checks file")
    checks = {}
    for cid, entry in spec["checks"].items():
        need(token(cid) and type(entry) is dict and entry.keys() <= {"module", "args"}
             and type(entry.get("module")) is str and MODULE.fullmatch(entry["module"])
             and len(entry["module"]) <= 200, f"invalid check {cid!r}")
        args = entry.get("args", [])
        need(type(args) is list and len(args) <= 50 and all(
             type(x) is str and 0 < len(x) <= 512 and "\0" not in x for x in args),
             f"invalid check {cid!r}")
        checks[cid] = [entry["module"], *args]
    return checks

def check_env():
    keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONHASHSEED="0")
    return env

def kill_tree(proc):
    # A check may start its own processes. Stop the whole group, not just the child.
    if os.name == "nt":
        taskkill = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
        subprocess.run([taskkill, "/T", "/F", "/PID", str(proc.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        try:
            os.killpg(proc.pid, 9)
        except (ProcessLookupError, PermissionError):
            pass
    proc.kill()
    proc.wait()

def run_check(argv, repo, timeout):
    """Run one check; output goes to a bounded temporary file, never into memory."""
    with tempfile.TemporaryFile() as out:
        extra = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                 else {"start_new_session": True})
        started = time.monotonic()
        proc = subprocess.Popen(argv, cwd=repo, env=check_env(), stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT, **extra)
        observed = None
        while proc.poll() is None:
            if time.monotonic() - started > timeout:
                observed = "timeout"
            elif os.fstat(out.fileno()).st_size > OUTPUT_LIMIT:
                observed = "output_limit"
            if observed:
                break
            time.sleep(0.05)
        code = proc.returncode
        kill_tree(proc)  # also reaps descendants left behind by a finished check
        if observed is None:
            observed = "pass" if code == 0 else "fail"
        digest, size = hashlib.sha256(), 0
        out.seek(0)
        while size < OUTPUT_LIMIT + 65536 and (chunk := out.read(65536)):
            digest.update(chunk)
            size += len(chunk)
        out.seek(max(0, size - 1000))
        tail = out.read(1000).decode("utf-8", "replace")
        return dict(observed=observed, exit_code=code if observed in ("pass", "fail") else None,
                    seconds=round(time.monotonic() - started, 3),
                    output_bytes=size, output_sha256=digest.hexdigest(), output_tail=tail)

def check(cp, repo, ref, execute, timeout):
    policy = policy_commit(repo, cp, ref)
    checks = read_checks(repo, policy)
    results, problems = [], []
    deadline = time.monotonic() + TOTAL_BUDGET
    for cid, claimed in sorted(cp["tests"].items()):
        entry = dict(criterion=cid, claimed=claimed)
        if cid not in checks:
            entry["verdict"] = "not_declared"
            if claimed != "not_run":
                problems.append(f"{cid} (claimed {claimed}, no declared check)")
            results.append(entry)
            continue
        entry["argv"] = [sys.executable, "-B", "-m", *checks[cid]]
        if not execute:
            results.append(dict(entry, verdict="planned"))
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            results.append(dict(entry, verdict="not_run_budget"))
            problems.append(f"{cid} (total time budget exhausted)")
            continue
        entry.update(run_check(entry["argv"], repo, min(timeout, remaining)))
        observed = entry["observed"]
        if observed not in ("pass", "fail"):
            entry["verdict"] = "error"
            problems.append(f"{cid} ({observed})")
        elif claimed == "not_run":
            entry["verdict"] = "unclaimed"
        elif claimed == observed:
            entry["verdict"] = "verified"
        else:
            entry["verdict"] = "contradicted"
            problems.append(f"{cid} (claimed {claimed}, observed {observed})")
        results.append(entry)
    claims = [r for r in results if r["claimed"] != "not_run"]
    verified = sum(r["verdict"] == "verified" for r in claims)
    ok = bool(execute and claims and verified == len(claims) and not problems)
    if not execute:
        planned = sum(r["verdict"] == "planned" for r in results)
        summary = f"dry run: {planned} checks planned from {ref}; pass --run to execute"
    else:
        summary = f"{verified} of {len(claims)} claims verified"
        if not claims:
            summary = "no pass or fail claims to verify"
        if problems:
            summary += "; not verified: " + ", ".join(problems)
    head_after = git(repo, "rev-parse", "HEAD").strip()
    tree_clean = not git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    return dict(task=cp["task"], head=cp["head"], executed=execute, ok=ok,
                checks_file=CHECKS_FILE, policy_ref=ref, policy_commit=policy,
                results=results, summary=summary, problems=len(problems),
                head_unchanged_after=head_after == cp["head"], tree_clean_after=tree_clean)

def now():
    return datetime.now(timezone.utc).isoformat()

DEFAULT_BASES = ("refs/remotes/origin/HEAD", "refs/heads/main", "refs/heads/master",
                 "refs/remotes/origin/main", "refs/remotes/origin/master")

def commit_id(repo, rev):
    need(0 < len(rev) <= 256 and not rev.startswith("-") and "\0" not in rev,
         "invalid base revision")
    try:
        return git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options",
                   rev + "^{commit}").strip()
    except subprocess.CalledProcessError:
        raise ValueError("invalid base revision") from None

def default_base(repo, branch):
    # After `git clone --branch <feature>`, origin/HEAD names the feature branch itself, and
    # the merge base with it is the sender's head. Skip any candidate that is this branch.
    own = {f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"}
    for ref in DEFAULT_BASES:
        try:
            name = git(repo, "rev-parse", "--verify", "--quiet", "--symbolic-full-name",
                       "--end-of-options", ref).strip()
            if name in own:
                continue
            git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", ref + "^{commit}")
            return git(repo, "merge-base", "HEAD", ref).strip()
        except subprocess.CalledProcessError:
            continue
    raise ValueError("no base found; pass --base, or --db for a task in the queue")

def recorded(db, task):
    # Base and scope are fixed once a task is in the queue, so a receiver's draft takes them
    # from there rather than from its clone's idea of the default branch.
    if not db or not Path(db).is_file():
        return {}
    uri = Path(db).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, timeout=5, uri=True)) as c:
        try:
            row = c.execute("SELECT checkpoint FROM tasks WHERE task=?", (task,)).fetchone()
        except sqlite3.OperationalError:
            return {}
    return json.loads(row[0]) if row else {}

def draft(a):
    # Git supplies branch, head, base and scope; the caller supplies only intent. The result
    # goes through validate, so a draft is never something validate would refuse.
    repo = a.repo
    known = recorded(a.db, a.task)
    try:
        branch = git(repo, "symbolic-ref", "--short", "HEAD").strip()
    except subprocess.CalledProcessError:
        raise ValueError("detached HEAD; check out the feature branch") from None
    head = git(repo, "rev-parse", "HEAD").strip()
    if a.base is not None:
        base = commit_id(repo, a.base)
    else:
        base = known.get("base") or default_base(repo, branch)
    scope = a.scope if a.scope is not None else known.get("scope")
    notice = None
    if scope is None:
        paths = [p for p in git(repo, "log", "--no-show-signature", "--format=", "--name-only",
                 "-z", "--no-renames", "--no-ext-diff", f"{base}..{head}").split("\0") if p]
        common = []
        for parts in zip(*(p.split("/")[:-1] for p in paths)):
            if len(set(parts)) > 1:
                break
            common.append(parts[0])
        need(paths, "cannot infer scope; pass --scope")
        scope = "/".join(common) or ROOT
        if scope == ROOT:
            # Scope is fixed at init, so say what widened it while the sender can still narrow it.
            top = sorted({p.split("/")[0] + ("/" if "/" in p else "") for p in paths})
            shown = ", ".join(top[:DETAIL_ITEMS]) + (", ..." if len(top) > DETAIL_ITEMS else "")
            notice = f'scope "." because commits touch {shown}; pass --scope to narrow'
    criteria = a.done + a.pending
    tests = dict.fromkeys(criteria, "not_run")
    for item in a.result:
        cid, _, status = item.partition("=")
        need(status in ("pass", "fail", "not_run"), "invalid result; use ID=pass, ID=fail or ID=not_run")
        need(cid in tests, "result for an unknown criterion", criterion=cid)
        tests[cid] = status
    unproven = [c for c in a.done if not any(r.partition("=")[0] == c for r in a.result)]
    need(not unproven, "completed criteria need a result", missing=unproven)
    action = None
    if a.next_edit or a.next_test:
        action = {"kind": "edit", "path": a.next_edit} if a.next_edit else {"kind": "test", "path": a.next_test}
    need(action or not a.pending, "pending criteria need --next-edit or --next-test")
    cp = dict(version=1, task=a.task, owner=a.owner, branch=branch, base=base, head=head,
              scope=scope, completed=a.done, pending=a.pending, tests=tests, next=action,
              blockers=a.blocker)
    cp = validate(cp, repo)
    if notice:
        print(json.dumps({"notice": notice}) if Parser.json_errors else
              printable(f"patchferry: {notice}"), file=sys.stderr)
    return cp

def run(a):
    if a.op == "draft":
        return draft(a)
    if a.op == "validate":
        return validate(read_checkpoint(a.checkpoint),a.repo)
    if a.op == "check":
        need(0 < a.timeout <= 600, "timeout must be 1 to 600 seconds")
        return check(validate(read_checkpoint(a.checkpoint),a.repo), a.repo, a.policy_ref,
                     a.run, a.timeout)
    if a.op == "init":
        cp = validate(read_checkpoint(a.checkpoint),a.repo)
        need(cp["pending"],"initial checkpoint requires pending work")
        need(all(token(x) for x in a.allow) and cp["owner"] in a.allow, "owner not authorized")
        need(a.require, "missing required test result")
        missing = [k for k in a.require if k not in cp["tests"]]
        need(not missing, "missing required test result", missing=missing)
        need(set(a.require) <= set(cp["completed"]+cp["pending"]), "required tests must be tracked as criteria")
        need(all(cp["tests"][k] == "pass" for k in a.require if k in cp["completed"]),
             "completed criteria require passing test evidence")
    else:
        need(Path(a.db).is_file(),"queue missing; initialize it first")
    read_only = a.op in {"inspect", "resume"}
    database = Path(a.db).resolve().as_uri() + ("?mode=ro" if read_only else "")
    with closing(sqlite3.connect(database, timeout=5, uri=True)) as c, c:
        c.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
        if a.op == "init":
            c.execute("""CREATE TABLE IF NOT EXISTS tasks (
                task TEXT PRIMARY KEY, owner TEXT, generation INTEGER, status TEXT,
                checkpoint TEXT, allowed TEXT, required TEXT, unavailable TEXT, updated TEXT)""")
            try:
                c.execute("INSERT INTO tasks VALUES (?,?,1,'active',?,?,?,'[]',?)",
                          (cp["task"],cp["owner"],json.dumps(cp),json.dumps(a.allow),json.dumps(a.require),now()))
            except sqlite3.IntegrityError:
                raise ValueError("task already registered") from None
            return dict(task=cp["task"],owner=cp["owner"],generation=1,status="active")
        row = c.execute("SELECT owner,generation,status,checkpoint,allowed,required,unavailable,updated "
                        "FROM tasks WHERE task=?",(a.task,)).fetchone()
        need(row is not None,"unknown task")
        owner,gen,status,raw,allowed,required,unavailable,updated = row
        cp = json.loads(raw)
        allowed,required,unavailable = map(json.loads,(allowed,required,unavailable))
        if a.op == "inspect":
            return dict(task=a.task, owner=owner, generation=gen, status=status,
                        head=cp["head"], available=[actor for actor in allowed if actor not in unavailable],
                        checkpointed_at=updated)
        need(a.actor in allowed,"provider not authorized")
        need(a.generation == gen,"stale lease generation", current=gen, given=a.generation)
        if a.op == "claim":
            need(status == "interrupted","task is not available for claim")
            need(a.actor not in unavailable,"provider marked unavailable")
            validate(cp,a.repo)
            owner,status = a.actor,"active"
            cp["owner"] = owner
        else:
            need(owner == a.actor and status == "active","no active lease for this provider")
            if a.op == "interrupt":
                unavailable.append(owner)
                status="interrupted"
            elif a.op == "resume":
                verified = validate(cp,a.repo)
                nxt = verified["next"]
                argv = [sys.executable, "-B", "-m", "unittest", "discover", "-s",
                        posixpath.dirname(nxt["path"]) or ".", "-p", posixpath.basename(nxt["path"])] if nxt and nxt["kind"] == "test" else None
                return dict(verified,generation=gen,status=status,checkpointed_at=updated,next_argv=argv)
            else:
                replacement=validate(read_checkpoint(a.checkpoint),a.repo)
                changed=[k for k in ("task","owner","base","scope","branch") if cp[k]!=replacement[k]]
                need(not changed, "checkpoint policy changed", fields=changed)
                ancestor(a.repo,cp["head"],replacement["head"])
                criteria = set(cp["completed"]+cp["pending"])
                need(criteria == set(replacement["completed"]+replacement["pending"]),
                     "acceptance criteria changed")
                missing = [k for k in required if k not in replacement["tests"]]
                need(not missing, "missing required test result", missing=missing)
                need(all(replacement["tests"][k]=="pass" for k in required if k in replacement["completed"]),
                     "completed criteria require passing test evidence")
                if a.op == "finish":
                    need(not replacement["pending"] and not replacement["blockers"] and
                         all(replacement["tests"][k]=="pass" for k in required),
                         "cannot finish without all criteria and required tests passing")
                    status="done"
                else:
                    need(replacement["pending"],"use finish when no criteria remain")
                cp=replacement
        c.execute("UPDATE tasks SET owner=?,generation=?,status=?,checkpoint=?,unavailable=?,updated=? WHERE task=?",
                  (owner,gen+1,status,json.dumps(cp),json.dumps(unavailable),now(),a.task))
        return dict(task=a.task,owner=owner,generation=gen+1,status=status)

class Parser(argparse.ArgumentParser):
    json_errors = False

    def error(self, message):
        if Parser.json_errors:
            report(f"usage: {message}", {"usage": self.format_usage().strip()}, True)
            sys.exit(2)
        super().error(printable(message))

def report(message, details=None, as_json=False):
    # Text stays "patchferry: <message>". JSON is one line on stderr; json.dumps escapes
    # control characters, so neither form can drive the reader's terminal.
    if as_json:
        error = {"error": printable(message)}
        if details:
            error["details"] = details
        error["exit_code"] = 2
        print(json.dumps(error), file=sys.stderr)
    else:
        print(f"patchferry: {printable(message)}", file=sys.stderr)

def main():
    as_json = Parser.json_errors = "--errors=json" in sys.argv or any(
        a == "--errors" and b == "json" for a, b in zip(sys.argv, sys.argv[1:]))
    parser=Parser(prog="patchferry", description=__doc__)
    parser.add_argument("--version", action="version", version="%(prog)s 0.1.1")
    parser.add_argument("--db", help="path to a local SQLite queue, outside the checkout")
    parser.add_argument("--repo", default=".", help="checkout root (default: current directory)")
    parser.add_argument("--errors", choices=("text","json"), default="text",
                        help="error format on stderr: text (default) or one JSON object per error")

    sub=parser.add_subparsers(dest="op",required=True)
    sub.add_parser("validate").add_argument("checkpoint")
    p=sub.add_parser("check", help="re-run the repository's declared checks and compare them with the checkpoint's claims")
    p.add_argument("checkpoint")
    p.add_argument("--policy-ref", required=True,
                   help="trusted revision holding .patchferry/checks.json, such as main (never the task branch)")
    p.add_argument("--run", action="store_true", help="execute the checks (default: show the plan only)")
    p.add_argument("--timeout", type=int, default=120, help="seconds per check (1-600, default 120)")
    sub.add_parser("inspect").add_argument("task")
    p=sub.add_parser("draft", help="print a checkpoint filled in from Git (branch, head, base, scope)")
    p.add_argument("--task", required=True)
    p.add_argument("--owner", required=True)
    p.add_argument("--base", help="commit before the first change (default: the queued task's base, else the merge base with main)")
    p.add_argument("--scope", help="directory every change is in (default: the queued task's scope, else inferred from the commits)")
    p.add_argument("--done", action="append", default=[], metavar="ID", help="completed criterion")
    p.add_argument("--pending", action="append", default=[], metavar="ID", help="pending criterion")
    p.add_argument("--result", action="append", default=[], metavar="ID=STATUS",
                   help="observed result: pass, fail or not_run (default not_run)")
    p.add_argument("--blocker", action="append", default=[], metavar="ID")
    nxt=p.add_mutually_exclusive_group()
    nxt.add_argument("--next-edit", metavar="PATH")
    nxt.add_argument("--next-test", metavar="PATH")
    p=sub.add_parser("init")
    p.add_argument("checkpoint")
    p.add_argument("--allow",action="append",required=True)
    p.add_argument("--require",action="append",required=True)
    for op in ("claim","interrupt","resume","save","finish"):
        p=sub.add_parser(op)
        p.add_argument("task")
        p.add_argument("actor")
        p.add_argument("generation",type=int)
        if op in ("save","finish"):
            p.add_argument("checkpoint")
    a=parser.parse_args()
    if a.op not in ("validate", "check", "draft") and a.db is None:
        parser.error("--db is required for queue operations")
    try:
        result = run(a)
        print(json.dumps(result,sort_keys=True))
    except (ValueError,OSError,sqlite3.Error,subprocess.SubprocessError) as exc:
        report(exc, getattr(exc, "details", None), as_json)
        return 2
    return 1 if a.op == "check" and a.run and not result["ok"] else 0

if __name__=="__main__":
    sys.exit(main())
