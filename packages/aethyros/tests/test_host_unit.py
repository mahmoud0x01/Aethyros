"""the Linux host's engine configuration and the guard in front of the interface's relays."""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from aethyros import host as H


def test_engine_config_has_aethyros_agents_no_free_tier_and_its_mcp_server(tmp_path):
    (tmp_path / "providers.json").write_text(json.dumps({"providers": [
        {"id": "numes", "name": "Numes", "baseURL": "https://api.numes.ai/v1",
         "models": [{"id": "ergo", "name": "Ergo", "context": 32000, "tools": True}]}]}))
    config = H.engine_config(tmp_path, Path("/res"), Path("/res/python/bin/python3.12"))
    assert "opencode" in config["disabled_providers"]
    assert {H.WORKER, H.BRAIN, H.DIRECT} <= set(config["agent"])
    assert config["agent"][H.WORKER]["permission"]["bash"] == "ask"
    assert config["agent"][H.DIRECT]["permission"]["aethyros_skills_add_skill"] == "ask"
    assert config["agent"][H.WORKER]["permission"]["task"]["aethyros-researcher"] == "allow"
    assert config["agent"]["aethyros-researcher"]["permission"]["edit"] == "deny"
    for name in (H.WORKER, H.DIRECT):
        assert config["agent"][name]["permission"]["task"]["aethyros-evaluator"] == "allow"
    evaluator = config["agent"]["aethyros-evaluator"]
    assert evaluator["mode"] == "subagent"
    assert all(evaluator["permission"][tool] == "deny"
               for tool in ("edit", "bash", "task", "aethyros_skills_add_skill", "aethyros_add_skill"))
    assert config["mcp"]["aethyros_skills"]["command"][-1] == "--skills"
    assert config["agent"][H.BRAIN]["prompt"].startswith("You are Aethyros")
    assert config["mcp"]["aethyros"]["command"][-1] == "/res/aethyros/mcp_server.py"
    numes = config["provider"]["numes"]
    assert numes["npm"] == "@ai-sdk/openai-compatible" and numes["models"]["ergo"]["limit"] == {"context": 32000, "output": 16384}


def test_a_provider_the_user_configured_is_not_replaced(tmp_path, monkeypatch):
    (tmp_path / "providers.json").write_text(json.dumps({"providers": [{"id": "x", "name": "X", "baseURL": "https://x", "models": []}]}))
    monkeypatch.setenv("AETHYROS_ENGINE_CONFIG_CONTENT", json.dumps({"provider": {"x": {"name": "Mine"}}}))
    assert H.engine_config(tmp_path, Path("/r"), Path("/p"))["provider"]["x"] == {"name": "Mine"}


class FakeHost:
    def __init__(self, root):
        self.root, self.resources = root, root
        self.key = "secret-key"
        self.workspace = root
        self.logs = root
        self.engine = self.service = None
        self.restarting = __import__("threading").Lock()
        (root / "ui").mkdir()
        (root / "ui" / "index.html").write_text("<!doctype html><title>Aethyros</title>")


def test_the_interface_needs_the_launch_key_and_same_origin_calls(tmp_path):
    client = TestClient(H.app_for(FakeHost(tmp_path)), base_url="http://127.0.0.1:5000")
    assert client.get("/").status_code == 401
    assert client.get("/host/info").status_code == 401
    assert client.get("/?k=wrong", follow_redirects=False).status_code == 403
    login = client.get("/?k=secret-key&shell=1", follow_redirects=False)
    assert login.status_code == 200 and "<title>Aethyros" in login.text and "httponly" in login.headers["set-cookie"].lower()
    assert client.cookies.get("aethyros_shell") == "1"
    assert client.get("/").status_code == 200 and "Content-Security-Policy" in client.get("/").headers
    assert client.get("/host/info").json()["engine"] is False
    assert client.get("/host/info", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.get("/ui/../../etc/passwd").status_code in (404, 400)


def test_chats_prefs_and_uploads_stay_in_the_data_folder(tmp_path):
    client = TestClient(H.app_for(FakeHost(tmp_path)), base_url="http://127.0.0.1:5000")
    client.get("/?k=secret-key", follow_redirects=False)
    assert client.get("/host/chats").json() == {"chats": []}
    assert client.put("/host/chats", json={"chats": [{"id": "c1", "turns": []}]}).json() == {"ok": True}
    assert client.get("/host/chats").json()["chats"][0]["id"] == "c1"
    assert client.put("/host/chats", json={"nope": 1}).status_code == 422
    client.put("/host/prefs", json={"theme": "light"})
    assert client.get("/host/prefs").json() == {"theme": "light"}
    saved = client.post("/host/upload?name=../../evil name.png", content=b"\x89PNG").json()
    assert Path(saved["path"]).parent.parent == tmp_path / "uploads" and saved["name"] == "evil name.png"
    assert Path(saved["path"]).read_bytes() == b"\x89PNG"
