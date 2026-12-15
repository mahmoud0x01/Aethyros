"""Local skill catalog and task routing shared by the desktop settings and MCP."""
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock


# Task classification and progressive loading, adapted from the user's Harness skill router.
CATEGORIES = {
    "coding": ("Code", ("code", "bug", "fix", "refactor", "feature", "implementation", "test"), ("karpathy-guidelines", "graphify")),
    "interface": ("Interface design", ("design", "ui", "website", "landing page", "dashboard", "interface", "app screen"),
                  ("impeccable", "ui-ux-pro-max", "frontend-design", "exodeui-glass", "liquid-glass", "design-taste-frontend")),
    "audit": ("Design review", ("audit", "accessibility", "critique", "design review"), ("impeccable", "ui-ux-pro-max")),
    "graphics": ("Graphics", ("vector", "graphic", "penpot", "design canvas", "logo"), ("penpot-design", "brand-intake")),
    "motion": ("Video and animation", ("video", "animation", "motion", "reel", "explainer", "godot"),
               ("motion-art-direction", "hyperframes", "godot-3d-motion", "explainer-default", "explainer-high-energy")),
    "writing": ("Writing", ("writing", "rewrite", "copy", "edit prose", "report", "article"),
                ("process-business-writing", "stop-slop", "unslop")),
    "career": ("Career materials", ("résumé", "resume", "cv", "recruiter", "job application", "cover letter"),
               ("natural-application-writing",)),
    "business": ("Business research", ("business", "market research", "startup", "customer discovery"), ("business-idea-eval",)),
    "general": ("General", (), ()),
}
SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
TEXT_FILES = {".md", ".mdx", ".txt", ".json", ".yaml", ".yml", ".toml", ".py", ".js", ".mjs", ".ts", ".css", ".html", ".sh", ".csv", ".rb"}
MAX_RESOURCE = 512_000


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(text)
            file.flush()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def description(text):
    header = text.split("---", 2)[1] if text.startswith("---\n") and text.count("---") >= 2 else ""
    caption = re.search(r"(?m)^description:[ \t]*([^\n]*)(\n(?:[ \t]+[^\n]*\n?)*)?", header)
    if not caption:
        return next((line.strip()[:360] for line in text.splitlines() if line.strip() and not line.startswith("#")), "")
    return " ".join((caption[1].strip().strip("\"' >|-") + " " + (caption[2] or "")).split())[:360]


class SkillLibrary:
    def __init__(self, data):
        self.root = Path(data) / "skills"
        self.preferences = Path(data) / "skill-routing.json"
        self.lock = RLock()

    def import_local(self, roots=None):
        """Copy portable skill resources in Harness's root order. Never read its state or policy files."""
        if roots is None:
            roots = [Path.home() / p for p in (".agents/skills", ".config/opencode/skills", ".claude/skills", ".qoder/skills")]
        added = 0
        with self.lock:
            for root in roots:
                if not root.is_dir():
                    continue
                for entry in sorted(root.iterdir()):
                    target = self.root / entry.name
                    if not SKILL_NAME.fullmatch(entry.name) or (target / "SKILL.md").exists():
                        continue
                    source = entry.resolve()
                    skill = source / "SKILL.md"
                    if not skill.is_file() or skill.is_symlink():
                        continue
                    for folder, dirs, files in os.walk(source):
                        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in {"node_modules", "__pycache__"}]
                        for filename in files:
                            file = Path(folder) / filename
                            if file.is_symlink() or filename.startswith(".") or not (file.suffix.lower() in TEXT_FILES or filename == "LICENSE"):
                                continue
                            if file.stat().st_size <= MAX_RESOURCE:
                                try:
                                    atomic_write(target / file.relative_to(source), file.read_text(encoding="utf-8"))
                                except UnicodeDecodeError:
                                    continue
                    added += (target / "SKILL.md").exists()
        return added

    def settings(self):
        if self.preferences.is_file():
            return json.loads(self.preferences.read_text())
        return {"disabled": {}, "added": {}}

    def catalog(self, category=None):
        settings = self.settings()
        if not self.root.exists():
            return []
        rows = []
        for folder in sorted(self.root.iterdir()):
            skill = folder / "SKILL.md"
            if not SKILL_NAME.fullmatch(folder.name) or not skill.is_file():
                continue
            extra = settings["added"].get(folder.name, [])
            kinds = [key for key, (_, _, leads) in CATEGORIES.items() if folder.name in leads or key in extra]
            disabled = settings["disabled"].get(folder.name, [])
            rows.append({"name": folder.name, "description": description(skill.read_text()), "task_types": kinds,
                         "disabled_for": disabled, "enabled": category not in disabled})
        return rows

    def configure(self, name, category, enabled):
        if category not in CATEGORIES or name not in {row["name"] for row in self.catalog()}:
            raise ValueError("Unknown skill or task type.")
        with self.lock:
            settings = self.settings()
            disabled = set(settings["disabled"].get(name, []))
            if enabled:
                disabled.discard(category)
            else:
                disabled.add(category)
            settings["disabled"][name] = sorted(disabled)
            atomic_write(self.preferences, json.dumps(settings))

    def add(self, name, markdown, task_types):
        if not SKILL_NAME.fullmatch(name) or not markdown.strip() or any(key not in CATEGORIES for key in task_types):
            raise ValueError("Use a lowercase skill name, Markdown instructions, and valid task types.")
        with self.lock:
            path = self.root / name / "SKILL.md"
            if path.exists():
                raise ValueError("That skill already exists.")
            atomic_write(path, markdown)
            settings = self.settings()
            settings["added"][name] = sorted(set(task_types))
            atomic_write(self.preferences, json.dumps(settings))

    def read(self, name, resource, offset, category=None):
        if not SKILL_NAME.fullmatch(name):
            raise ValueError("Unknown skill.")
        if category in self.settings()["disabled"].get(name, []):
            raise ValueError("This skill is disabled for this task type.")
        folder = (self.root / name).resolve()
        file = (folder / resource).resolve()
        if not folder.is_relative_to(self.root.resolve()) or not file.is_relative_to(folder) or not file.is_file():
            raise ValueError("That skill resource does not exist.")
        if file.stat().st_size > MAX_RESOURCE:
            raise ValueError("This skill resource is too large to load.")
        content = file.read_text(encoding="utf-8")
        end = offset + 16000
        return {"name": name, "resource": resource, "directory": str(folder), "content": content[offset:end],
                "next_offset": end if end < len(content) else None}

    def route(self, task, category=None):
        text = task.casefold()
        if not category:
            scores = {key: sum(1 + len(term) // 6 for term in words
                               if re.search(r"\b" + re.escape(term) + r"(?:s|es)?\b", text))
                      for key, (_, words, _) in CATEGORIES.items()}
            category = max(scores, key=scores.get) if max(scores.values()) else "general"
        rows = [row for row in self.catalog(category) if row["enabled"]]
        names = {row["name"] for row in rows}
        explicit = [row["name"] for row in rows if text.strip() == row["name"] or re.search(
            (r"(?:\buse\s+|\bskill:\s*)" if "-" not in row["name"] else r"(?<![\w-])")
            + re.escape(row["name"]) + r"(?![\w-])", text)]
        leads = [name for name in CATEGORIES[category][2] if name in names]
        additional = [row["name"] for row in rows if category in row["task_types"] and row["name"] not in leads]
        recommendation = (explicit or leads[:1]) + [name for name in additional[:4] if name not in explicit]
        options = []
        if category == "interface" and not explicit:
            glass = [name for name in ("exodeui-glass", "liquid-glass") if name in names]
            minimal = [name for name in ("impeccable", "frontend-design") if name in names]
            wants_glass = re.search(r"\b(glass|frosted|translucent)\b", text)
            wants_minimal = re.search(r"\b(minimal(?:ist)?|flat|simple|restrained)\b", text)
            if wants_glass and not wants_minimal and glass:
                recommendation = glass[:1] + additional[:4]
            elif wants_minimal and not wants_glass and minimal:
                recommendation = minimal[:1] + additional[:4]
            elif glass and minimal:
                options = [{"label": "Liquid glass", "skills": glass}, {"label": "Minimalist", "skills": minimal}]
        return {"task_type": category, "recommended": [] if options else recommendation, "options": options,
                "question": "Which visual direction should this use?" if options else None}
