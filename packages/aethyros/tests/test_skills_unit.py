import pytest

from aethyros.skills import SkillLibrary


def test_local_skills_route_alternatives_and_respect_per_task_preferences(tmp_path):
    source = tmp_path / "source"
    for name in ("impeccable", "exodeui-glass", "design"):
        folder = source / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Example {name}\n---\n# Skill\n")
    library = SkillLibrary(tmp_path / "app")
    assert library.import_local([source]) == 3
    assert library.import_local([source]) == 0
    assert [option["label"] for option in library.route("design a dashboard")["options"]] == ["Liquid glass", "Minimalist"]
    assert library.route("design a liquid glass dashboard")["recommended"] == ["exodeui-glass"]
    library.configure("exodeui-glass", "interface", False)
    assert library.route("design a dashboard")["recommended"] == ["impeccable"]
    with pytest.raises(ValueError, match="disabled"):
        library.read("exodeui-glass", "SKILL.md", 0, "interface")
    assert "# Skill" in library.read("exodeui-glass", "SKILL.md", 0, "coding")["content"]
    with pytest.raises(ValueError, match="does not exist"):
        library.read("exodeui-glass", "../design/SKILL.md", 0)
    library.add("workspace-layout", "# Layout\nA custom layout skill.", ["interface"])
    assert "workspace-layout" in library.route("design a dashboard")["recommended"]
