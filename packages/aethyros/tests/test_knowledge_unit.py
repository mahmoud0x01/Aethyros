"""Aethyros knowledge (duo-v4) without a database: recognizing subjects, what changed on disk, and the rules on
what Aethyros's brain may save."""
import os
import subprocess
import time

import pytest

from aethyros import knowledge as K


def test_paths_repositories_and_names_are_recognized_in_a_message():
    text = ("investigate /Users/dev/projects/acme-app and that project inside it; also ~/code/x, the "
            "route /v1/tasks, https://github.com/mahmoud0x01/aethyros.git and `/Users/me/a/b.py`.")
    found = K.anchors(text)
    assert found[0] == "/Users/dev/projects/acme-app"
    assert os.path.expanduser("~/code/x") in found and "/Users/me/a/b.py" in found
    assert "github.com/mahmoud0x01/aethyros" in found
    assert not any(a.startswith("/v1") for a in found)          # an API route is not a local path
    assert "acme-app" in K.names(text)


def test_relation_covers_the_same_subject_a_folder_inside_it_and_a_parent_that_contains_it():
    known = "/Users/me/work/app"
    assert K.relation(known, "/Users/me/work/app") == "same"
    assert K.relation(known, "/Users/me/work/app/src/x.py") == "inside"
    assert K.relation(known, "/Users/me/work") == "contains"          # "investigate path_xy and the project inside it"
    assert K.relation(known, "/Users/me/work/application") is None


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t"})


@pytest.mark.skipif(not K.shutil.which("git"), reason="needs git")
def test_a_git_project_reports_new_commits_and_edited_files_since_it_was_learned(tmp_path):
    repo = tmp_path / "proj"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("a = 1\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "one")
    assert K.project_root(str(repo / "src" / "a.py")) == str(repo)
    then = K.fingerprint(str(repo))
    assert K.changes(str(repo), then)["state"] == "unchanged"
    (repo / "src" / "b.py").write_text("b = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "two")
    (repo / "src" / "a.py").write_text("a = 3\n")
    change = K.changes(str(repo), then)
    assert change["state"] == "changed" and change["commits"] == 1
    assert set(change["files"]) >= {"src/b.py", "src/a.py"}
    assert "1 new commit" in K.since_line(change) and "src/b.py" in K.since_line(change)


def test_a_plain_folder_reports_files_modified_since(tmp_path):
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "one.txt").write_text("1")
    old = time.time() - 100
    os.utime(folder / "one.txt", (old, old))
    then = K.fingerprint(str(folder))
    assert K.changes(str(folder), then)["state"] == "unchanged"
    (folder / "two.txt").write_text("2")
    change = K.changes(str(folder), then)
    assert change["state"] == "changed" and change["files"] == ["two.txt"]
    assert K.changes(str(tmp_path / "gone"), then)["state"] == "missing"


def lesson(**kw):
    base = {"kind": "knowledge", "subject": "/Users/me/app", "title": "The app", "evidence": ["read README.md"],
            "body": "A SwiftUI app with a Python service; build with swift build; tests with pytest.", "confidence": 0.8}
    return K.Lesson.model_validate({**base, **kw})


def test_aethyros_rules_on_what_its_brain_wants_to_remember():
    assert K.check_lesson(lesson(), set(), {}) is None
    assert "evidence" in K.check_lesson(lesson(evidence=[]), set(), {})
    assert "confidence" in K.check_lesson(lesson(confidence=0.4), set(), {})
    assert "unknown memory" in K.check_lesson(lesson(replaces=9), set(), {})
    assert K.check_lesson(lesson(replaces=9), {9}, {}) is None
    technique = lesson(kind="technique", subject="padding oracle", applies="CBC decryption with an error oracle")
    assert K.check_lesson(technique, set(), {}) is None
    principle = lesson(kind="abstraction", subject="check the oracle", applies="crypto CTF challenges", sources=[4])
    assert "earlier memory" in K.check_lesson(principle, set(), {})            # nothing from another session to generalize
    assert K.check_lesson(principle, set(), {4: "task-1"}) is None


def test_lessons_ignore_extra_fields_and_nulls_from_the_model():
    parsed = K.Lessons.model_validate_json('{"episode": null, "lessons": [{"kind": "technique", "title": "t", "body": "b", '
                                           '"applies": null, "evidence": null, "note": "extra"}], "mood": "fine"}')
    assert parsed.episode == "" and parsed.lessons[0].applies == "" and parsed.lessons[0].evidence == []
