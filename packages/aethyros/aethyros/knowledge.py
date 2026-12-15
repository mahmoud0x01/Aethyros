"""Aethyros knowledge (duo-v4): what Aethyros learned in earlier sessions, recalled in later ones.

Four kinds, one table (006.sql):
  knowledge    what is known about a subject: a project or path, a service, a system. A local path carries a fingerprint
               (git HEAD and working-tree state, or file times) so a later session can tell what changed since.
  technique    how a kind of problem was solved, and when that applies.
  episode      one session in a paragraph.
  abstraction  a principle shared by two or more sessions, with when it applies and the memories it generalizes.

Recognition is code first: paths, repositories and project names are pulled out of the user's message (and out of the
worker's tool calls) and matched against what Aethyros knows; a known local project is checked for changes on disk. Fuzzy
matches (similar problems, techniques, principles) are ranked by shared words and left to Aethyros's brain to judge.

Nothing here is evidence for a claim. Recalled memory reaches the worker labelled as memory, with its date and what
changed since.
"""
import hashlib
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, ClassVar, Literal

from psycopg.types.json import Jsonb
from pydantic import Field, StringConstraints, model_validator

from .contracts import Contract

KINDS = ("knowledge", "technique", "episode", "abstraction")
ROOTS = {"Users", "home", "Volumes", "opt", "srv", "var", "tmp", "private", "mnt", "root", "workspace", "workspaces",
         "Applications", "Library", "data", "projects", "src", "code"}
PATH = re.compile(r"(?<![\w.:/~])(~?/[\w.@+\-]+(?:/[\w.@+\-]+)*/?)")
REPO = re.compile(r"\b(?:https?://)?(?:www\.)?((?:github|gitlab|bitbucket)\.(?:com|org)/[\w.\-]+/[\w.\-]+)", re.I)
NAME = re.compile(r"\b[A-Za-z][\w]*(?:[-_.][\w]+)+\b|\b[a-z]+[A-Z][A-Za-z0-9]+\b")
WORD = re.compile(r"[a-z0-9]{3,}")
STOP = frozenset("""about after again all also and any are because been before being between both but can could did does
doing done during each few for from further get got had has have having her here hers him his how into its itself just
let may might more most must not now off once only other our ours out over own same she should some such than that the
their theirs them then there these they this those through too under until very was were what when where which while
who whom why will with would you your yours went gone goes going yes per via please tell show give make use using used
investigate check look inside project folder file files path paths directory dir code repo repository""".split())
MARKERS = ("package.json", "pyproject.toml", "Package.swift", "Cargo.toml", "go.mod", "pom.xml", "build.gradle",
           "Makefile", "CMakeLists.txt", "setup.py", "composer.json", "Gemfile")
SKIP = {".git", "node_modules", ".build", "__pycache__", ".venv", "venv", "dist", "build", ".next", "target", ".cache",
        "DerivedData", ".turbo", ".pytest_cache"}
SCAN_FILES = 4000
SCAN_DEPTH = 4
LIST = 30

# A match on a subject outranks a match on words; within words, the share of the query's distinctive words.
ANCHOR_SCORE = {"same": 1.0, "inside": 0.92, "contains": 0.85, "name": 0.75}
MIN_SHARED = 2
MIN_SHARE = 0.25


# ---- recognizing subjects --------------------------------------------------------------------------------------------

def normalize(path):
    text = path.strip().rstrip(".,;:!?)]}'\"`")
    expanded = os.path.expanduser(text)
    normal = os.path.normpath(expanded) if expanded else ""
    return normal if normal not in (".", "/") else ""


def anchors(text, limit=8):
    """Local paths and repository addresses named in a text, normalized, in order of appearance."""
    found = []
    for match in PATH.finditer(text or ""):
        raw = match.group(1)
        parts = [p for p in raw.split("/") if p]
        if not parts:
            continue
        if not raw.startswith("~") and (parts[0] not in ROOTS or len(parts) < 2):
            continue
        path = normalize(raw)
        if path and path not in found:
            found.append(path)
    for match in REPO.finditer(text or ""):
        repo = match.group(1).lower().removesuffix(".git")
        if repo not in found:
            found.append(repo)
    return found[:limit]


def names(text):
    """Identifier-like names (my-project, aethyros, myProject) that may name a known project without its path."""
    return {n.lower() for n in NAME.findall(text or "") if len(n) >= 4}


def terms(text, limit=24):
    seen = []
    for word in WORD.findall((text or "").lower()):
        if word not in STOP and word not in seen and not word.isdigit():
            seen.append(word)
    return seen[:limit]


def git_root(path):
    current = Path(path)
    for _ in range(12):
        if (current / ".git").exists():
            return current
        if current.parent == current:
            return None
        current = current.parent
    return None


def broad_folder(path):
    location = Path(os.path.normpath(path))
    home = Path.home()
    return location == home or location in home.parents


def has_project_marker(path):
    folder = Path(path)
    return (folder / ".git").exists() or any((folder / marker).exists() for marker in MARKERS)


def project_root(path):
    """The project a local path belongs to: its git repository, else the nearest folder with a build manifest, else the
    folder itself. Paths that do not exist (or are not local) are returned as given."""
    if not path.startswith("/"):
        return path
    p = Path(path).resolve()
    if broad_folder(p):
        return ""
    if not p.exists():
        return path
    if p.is_file():
        p = p.parent
    if (root := git_root(p)) and not broad_folder(root):
        return str(root)
    current = p
    for _ in range(6):
        if broad_folder(current):
            break
        if any((current / m).exists() for m in MARKERS):
            return str(current)
        current = current.parent
    return str(p)


def subject_anchors(subject, extra=()):
    """What identifies a subject: its normalized path and the project it belongs to."""
    out = []
    for value in [*anchors(subject), *extra]:
        for a in (value, project_root(value)):
            if a and a not in out and (not a.startswith("/") or not broad_folder(a)):
                out.append(a)
    if not out and subject.strip() and not subject.strip().startswith(("/", "~")):
        out.append(subject.strip().lower()[:200])
    return out[:6]


def relation(memory_anchor, wanted):
    """How a remembered subject relates to one named now: the same, the one named is inside it, or it is inside the
    one named (a parent folder that contains a known project)."""
    if any(p.startswith("/") and broad_folder(p) for p in (memory_anchor, wanted)):
        return None
    if memory_anchor == wanted:
        return "same"
    if wanted.startswith(memory_anchor.rstrip("/") + "/"):
        return "inside"
    if memory_anchor.startswith(wanted.rstrip("/") + "/"):
        return "contains"
    return None


# ---- what changed on disk --------------------------------------------------------------------------------------------

def _git(root, *args):
    if not shutil.which("git"):
        return None
    try:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def _scan(path):
    """File count and newest modification time under a folder (bounded, heavy folders skipped)."""
    count, latest, base = 0, 0.0, str(path)
    for folder, dirs, files in os.walk(base):
        depth = folder[len(base):].count(os.sep)
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")] if depth < SCAN_DEPTH else []
        for name in files:
            try:
                stamp = os.stat(os.path.join(folder, name)).st_mtime
            except OSError:
                continue
            count += 1
            latest = max(latest, stamp)
            if count >= SCAN_FILES:
                return count, latest
    return count, latest


def _newer(path, since):
    out, base = [], str(path)
    for folder, dirs, files in os.walk(base):
        depth = folder[len(base):].count(os.sep)
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")] if depth < SCAN_DEPTH else []
        for name in files:
            full = os.path.join(folder, name)
            try:
                if os.stat(full).st_mtime > since + 1:
                    out.append(os.path.relpath(full, base))
            except OSError:
                continue
            if len(out) > 200:
                return out
    return out


def fingerprint(path):
    """The state of a local subject now: for a git repository its HEAD and working-tree state, otherwise the number of
    files and the newest modification time. None for a subject that is not a local path."""
    if not path or not path.startswith("/"):
        return None
    p = Path(path)
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if not p.exists():
        return {"exists": False, "at": at}
    root = git_root(p if p.is_dir() else p.parent)
    if root is not None and (head := _git(root, "rev-parse", "HEAD")):
        status = _git(root, "status", "--porcelain") or ""
        dirty = sorted({line[3:].strip() for line in status.splitlines() if len(line) > 3})
        stamps = []
        for name in dirty[:200]:
            try:
                stamps.append(f"{name}:{os.stat(root / name).st_mtime_ns}")
            except OSError:
                stamps.append(f"{name}:-")
        return {"exists": True, "git": head.strip(), "root": str(root), "at": at, "dirty_files": dirty[:200],
                "dirty": hashlib.sha256("\n".join(stamps).encode()).hexdigest()[:16]}
    if p.is_file():
        return {"exists": True, "files": 1, "latest": p.stat().st_mtime, "at": at}
    count, latest = _scan(p)
    return {"exists": True, "files": count, "latest": latest, "at": at}


def changes(path, then):
    """What changed in a local subject since its fingerprint was taken: {state: unchanged | changed | missing | unknown,
    commits, files (at most 30), more}."""
    now = fingerprint(path)
    if now is None or then is None:
        return {"state": "unknown"}
    if not now["exists"]:
        return {"state": "missing"}
    if then.get("git") and now.get("git"):
        root, files, commits = Path(now["root"]), set(), 0
        if then["git"] != now["git"]:
            counted = _git(root, "rev-list", "--count", f"{then['git']}..HEAD")
            commits = int(counted.strip()) if counted and counted.strip().isdigit() else 1
            files |= set((_git(root, "diff", "--name-only", then["git"], "HEAD") or "").split())
        if now["dirty"] != then.get("dirty"):
            before = set(then.get("dirty_files") or [])
            current = set(now["dirty_files"])
            files |= (current - before) or current
        listed = sorted(files)
        if not listed and not commits and now["dirty"] == then.get("dirty"):
            return {"state": "unchanged", "commits": 0, "files": [], "more": 0}
        return {"state": "changed", "commits": commits, "files": listed[:LIST], "more": max(0, len(listed) - LIST)}
    if "latest" in then and "latest" in now:
        newer = sorted(_newer(path, then["latest"])) if now["latest"] > then["latest"] + 1 else []
        state = "changed" if newer or now["files"] != then.get("files") else "unchanged"
        return {"state": state, "commits": 0, "files": newer[:LIST], "more": max(0, len(newer) - LIST)}
    return {"state": "unknown"}


def since_line(change):
    if change.get("state") == "unchanged":
        return "Nothing has changed there since (checked on disk just now)."
    if change.get("state") == "missing":
        return "That path no longer exists."
    if change.get("state") == "changed":
        parts = []
        if change.get("commits"):
            parts.append(f"{change['commits']} new commit{'s' if change['commits'] != 1 else ''}")
        files = change.get("files") or []
        if files:
            more = f" and {change['more']} more" if change.get("more") else ""
            parts.append(f"{len(files) + (change.get('more') or 0)} changed file(s): {', '.join(files[:12])}{more}")
        return "Changed since: " + ("; ".join(parts) or "files were modified") + ". Re-check only what your answer depends on among these."
    return "Aethyros could not check whether it changed since; verify anything your answer depends on."


# ---- what Aethyros's brain writes after a session (learn lens) ------------------------------------------------------------

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2400)]
Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=400)]


class Lesson(Contract):
    kind: Literal["knowledge", "technique", "abstraction"] = Field(
        description="knowledge: about a subject; technique: how a kind of problem was solved; abstraction: a principle "
                    "shared with earlier memories")
    subject: Line = Field("", description="knowledge: the thing it is about, as an absolute path when it is a local "
                                          "folder or file, else its name; technique: the kind of problem; abstraction: the principle's name")
    title: Line = Field(description="One line a person would recognize it by")
    body: Text = Field(description="knowledge: a briefing that saves the next session from investigating again (what "
                                   "it is, structure, key files, how to build and test, conventions, current state); "
                                   "technique: the approach that worked and why; abstraction: the principle and how to apply it")
    applies: Line = Field("", description="technique and abstraction: when it applies (kinds of tasks, symptoms, words)")
    evidence: list[Line] = Field(default_factory=list, max_length=8, description="What it rests on: files read, commands "
                                                                                 "and their output, test names")
    sources: list[int] = Field(default_factory=list, max_length=8, description="abstraction: ids of the earlier memories "
                                                                               "(in 'related') it generalizes")
    replaces: int | None = Field(None, description="the id of an earlier memory (in 'known') this one updates")
    confidence: float = Field(0.7, ge=0, le=1)

    @model_validator(mode="before")
    @classmethod
    def nulls(cls, data):
        if isinstance(data, dict):
            data = {k: v for k, v in data.items() if k in cls.model_fields}       # extra keys from the model are ignored
            data = {**data, **{k: [] for k in ("evidence", "sources") if data.get(k, ...) is None},
                    **{k: "" for k in ("subject", "applies") if data.get(k, ...) is None},
                    **({"confidence": 0.7} if data.get("confidence", ...) is None else {})}
        return data


class Lessons(Contract):
    FRAME: ClassVar[str] = "agent"
    episode: Text = Field("", description="The session in one paragraph: what was asked, what was done, how it ended")
    lessons: list[Lesson] = Field(default_factory=list, max_length=6)

    @model_validator(mode="before")
    @classmethod
    def nulls(cls, data):
        if isinstance(data, dict):
            data = {k: v for k, v in data.items() if k in cls.model_fields}
            data = {**data, **({"lessons": []} if data.get("lessons", ...) is None else {}),
                    **({"episode": ""} if data.get("episode", ...) is None else {})}
        return data


def check_lesson(lesson, known_ids, related):
    """Aethyros rules on what its brain wants to remember. None when acceptable, else the reason.
    related: {id: task_id} of the earlier memories shown to the brain."""
    if lesson.confidence < 0.6:
        return "confidence below 0.6"
    if len(lesson.body) < 40:
        return "body too short to be useful"
    if lesson.kind == "knowledge":
        if not lesson.subject:
            return "knowledge needs a subject"
        if not lesson.evidence:
            return "knowledge needs evidence"
    if lesson.kind == "technique" and (not lesson.applies or not lesson.evidence):
        return "a technique needs 'applies' and evidence"
    if lesson.kind == "abstraction":
        if not lesson.applies:
            return "an abstraction needs 'applies'"
        cited = [s for s in lesson.sources if s in related]
        if not cited:
            return "an abstraction must generalize at least one earlier memory from another session"
    if lesson.replaces is not None and lesson.replaces not in known_ids:
        return "replaces an unknown memory"
    return None


# ---- the store -------------------------------------------------------------------------------------------------------

COLUMNS = ("id, kind, subject, anchors, title, body, applies, evidence, sources, fingerprint, task_id, session, confidence, "
           "uses, created_at")


def card(row, change=None, match=None, score=None):
    """A memory as the trace, the brain and the app see it."""
    out = {"id": row["id"], "kind": row["kind"], "subject": row["subject"], "title": row["title"],
           "learned": row["created_at"].isoformat(timespec="seconds") if row.get("created_at") else None,
           "uses": row.get("uses", 0)}
    if match:
        out["match"] = match
    if score is not None:
        out["score"] = round(score, 3)
    if change is not None:
        out["since"] = change
    return out


class Knowledge:
    def __init__(self, store, principal="local", project=None, contextual=False):
        self.store, self.principal = store, principal
        self.project = project
        self.contextual = contextual

    def in_project(self, row):
        return bool(self.project and any(relation(self.project, anchor) in ("same", "inside") for anchor in row["anchors"]))

    def add(self, kind, title, body, *, subject="", anchors=(), applies="", evidence=(), sources=(), fingerprint=None,
            task_id=None, session=None, confidence=0.7, replaces=None):
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind}")
        with self.store.connect() as db:
            row = db.execute(f"""INSERT INTO aethyros_knowledge(principal, kind, subject, anchors, title, body, applies, evidence,
                                     sources, fingerprint, task_id, session, confidence)
                                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                             (self.principal, kind, subject[:400], list(anchors)[:8], title[:400], body[:4000], applies[:400],
                              Jsonb(list(evidence)[:8]), list(sources)[:8], Jsonb(fingerprint) if fingerprint else None,
                              task_id, session, float(confidence))).fetchone()
            if replaces is not None:
                db.execute("""UPDATE aethyros_knowledge SET superseded_by=%s, updated_at=now()
                              WHERE id=%s AND principal=%s AND superseded_by IS NULL""", (row["id"], replaces, self.principal))
            return row["id"]

    def get(self, ids):
        if not ids:
            return []
        with self.store.connect() as db:
            return db.execute(f"SELECT {COLUMNS} FROM aethyros_knowledge WHERE principal=%s AND id = ANY(%s)",
                              (self.principal, list(ids))).fetchall()

    def by_anchor(self, wanted, kinds=("knowledge",), exclude_session=None, limit=4):
        """Current memories whose subject is, contains, or sits inside one of the wanted anchors, or whose project folder
        is named (by its folder name) in the wanted names. Best relation first."""
        wanted = [w for w in wanted if w]
        if not wanted:
            return []
        with self.store.connect() as db:
            rows = db.execute(f"""SELECT {COLUMNS} FROM aethyros_knowledge
                                  WHERE principal=%s AND superseded_by IS NULL AND kind = ANY(%s) AND anchors <> '{{}}'
                                  ORDER BY created_at DESC LIMIT 500""", (self.principal, list(kinds))).fetchall()
        hits = {}
        paths = [w for w in wanted if "/" in w]
        labels = {w for w in wanted if "/" not in w}
        for row in rows:
            if exclude_session and row["session"] == exclude_session:
                continue
            best = None
            for anchor in row["anchors"]:
                if anchor.startswith("/") and broad_folder(anchor):
                    continue
                for w in paths:
                    rel = relation(anchor, w)
                    # A general parent path is not a request for every project nested underneath it.
                    if rel == "contains" and self.contextual and w != self.project:
                        continue
                    if rel and (best is None or ANCHOR_SCORE[rel] > ANCHOR_SCORE[best[0]]):
                        best = (rel, anchor)
                base = anchor.rstrip("/").rsplit("/", 1)[-1].lower()
                if best is None and len(base) >= 4 and base in labels:
                    best = ("name", anchor)
            if best and (row["id"] not in hits or ANCHOR_SCORE[best[0]] > hits[row["id"]][0]):
                hits[row["id"]] = (ANCHOR_SCORE[best[0]], best[0], row)
        # A basename shared by several projects is ambiguous unless the selected project resolves it.
        named_projects = {}
        for _, rel, row in hits.values():
            if rel == "name":
                for anchor in row["anchors"]:
                    base = anchor.rsplit("/", 1)[-1].lower()
                    if base in labels:
                        named_projects.setdefault(base, set()).add(anchor)
        ranked = sorted((h for h in hits.values() if h[1] != "name" or not self.contextual or self.in_project(h[2]) or
                         any(named_projects.get(a.rsplit("/", 1)[-1].lower()) == {a} for a in h[2]["anchors"])),
                        key=lambda h: (h[0], self.in_project(h[2]), h[2]["created_at"]), reverse=True)
        return [(row, rel, score) for score, rel, row in ranked[:limit]]

    def by_text(self, text, kinds=KINDS, exclude=(), exclude_session=None, limit=6):
        """Current memories sharing distinctive words with a text: at least two, and a quarter of the text's words."""
        wanted = terms(text)
        if len(wanted) < 2:
            return []
        query = " | ".join(wanted)
        with self.store.connect() as db:
            rows = db.execute(f"""SELECT {COLUMNS},
                                    ts_rank(to_tsvector('simple', subject || ' ' || title || ' ' || body || ' ' || applies),
                                            to_tsquery('simple', %s)) AS rank
                                  FROM aethyros_knowledge
                                  WHERE principal=%s AND superseded_by IS NULL AND kind = ANY(%s)
                                    AND to_tsvector('simple', subject || ' ' || title || ' ' || body || ' ' || applies)
                                        @@ to_tsquery('simple', %s)
                                  ORDER BY rank DESC, created_at DESC LIMIT 60""",
                              (query, self.principal, list(kinds), query)).fetchall()
        scored = []
        for row in rows:
            if row["id"] in exclude or (exclude_session and row["session"] == exclude_session):
                continue
            reusable = row["kind"] in ("technique", "abstraction")
            if self.contextual and not reusable and not self.in_project(row):
                continue
            have = set(terms(" ".join([row["subject"], row["title"], row["body"], row["applies"]]), 400))
            shared = sum(w in have for w in wanted)
            share = shared / min(len(wanted), 12)
            applies = len(set(wanted) & set(terms(row["applies"])))
            outside = self.contextual and not self.in_project(row)
            if shared >= MIN_SHARED and share >= MIN_SHARE and (not outside or applies >= 2):
                scored.append((share, float(row["rank"]), row))
        scored.sort(key=lambda s: (s[0], s[1], s[2]["created_at"]), reverse=True)
        return [(row, "words", share) for share, _, row in scored[:limit]]

    def used(self, ids):
        if ids:
            with self.store.connect() as db:
                db.execute("UPDATE aethyros_knowledge SET uses = uses + 1 WHERE principal=%s AND id = ANY(%s)",
                           (self.principal, list(ids)))

    def listing(self, kind=None, q=None, limit=50):
        if q:
            found = self.by_anchor(anchors(q) + list(names(q)), kinds=KINDS, limit=limit)
            seen = {r["id"] for r, _, _ in found}
            found += self.by_text(q, exclude=seen, limit=limit)
            return [{**self.detail_row(r), "match": rel} for r, rel, _ in found if kind in (None, r["kind"])][:limit]
        with self.store.connect() as db:
            rows = db.execute(f"""SELECT {COLUMNS} FROM aethyros_knowledge WHERE principal=%s AND superseded_by IS NULL
                                  AND (%s::text IS NULL OR kind=%s) ORDER BY created_at DESC LIMIT %s""",
                              (self.principal, kind, kind, limit)).fetchall()
        return [self.detail_row(r) for r in rows]

    @staticmethod
    def detail_row(row):
        return {**card(row), "body": row["body"], "applies": row["applies"], "anchors": list(row["anchors"]),
                "evidence": row["evidence"], "sources": list(row["sources"]), "task_id": row["task_id"],
                "confidence": row["confidence"]}

    def delete(self, memory_id):
        """Forget a memory and the earlier versions it replaced (otherwise the older version would come back)."""
        with self.store.connect() as db:
            gone = db.execute("""WITH RECURSIVE chain AS (
                                     SELECT id FROM aethyros_knowledge WHERE principal=%s AND id=%s
                                     UNION SELECT k.id FROM aethyros_knowledge k JOIN chain ON k.superseded_by = chain.id)
                                 DELETE FROM aethyros_knowledge WHERE id IN (SELECT id FROM chain) RETURNING id""",
                              (self.principal, memory_id)).fetchall()
            return bool(gone)


class Recall:
    """Aethyros memory as one running Aethyros turn may use it: retrieval and recording each switched on by the task's
    memory settings and the workspace's (the chat's Memory switch sets both)."""

    def __init__(self, knowledge, *, retrieve, record):
        self.knowledge, self.retrieve, self.record = knowledge, retrieve, record

    def subjects(self, text, exclude_session=None):
        """Known subjects named in a text (by path, repository or project name), each with what changed since."""
        if not self.retrieve:
            return []
        out = []
        wanted = ([self.knowledge.project] if self.knowledge.project else []) + anchors(text) + sorted(names(text))
        for row, rel, score in self.knowledge.by_anchor(wanted, exclude_session=exclude_session):
            anchor = next((a for a in row["anchors"] if a.startswith("/") and not broad_folder(a)), None)
            change = changes(anchor, row["fingerprint"]) if anchor and row["fingerprint"] else {"state": "unknown"}
            out.append((row, rel, score, change))
        return out

    def similar(self, text, exclude=(), exclude_session=None, kinds=("technique", "abstraction", "episode", "knowledge"), limit=5):
        if not self.retrieve:
            return []
        return self.knowledge.by_text(text, kinds=kinds, exclude=exclude, exclude_session=exclude_session, limit=limit)
