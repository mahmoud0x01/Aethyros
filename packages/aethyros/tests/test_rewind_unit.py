"""Edit and rewind: finding where a turn begins in the worker's session, rewinding to it, and dropping the
rewound messages before the chat continues. The engine is a scripted HTTP transport (MOCK), the session API's shapes."""
import asyncio
import json

import httpx

from aethyros import sessions as S


def user(mid, created):
    return {"info": {"id": mid, "role": "user", "time": {"created": created}}, "parts": []}


def reply(mid, created):
    return {"info": {"id": mid, "role": "assistant", "time": {"created": created}}, "parts": []}


class Engine:
    """One session's messages and revert mark, as the engine keeps them."""

    def __init__(self, messages, revert=None):
        self.messages, self.revert, self.calls = list(messages), revert, []

    def handle(self, request):
        path, method = request.url.path, request.method
        self.calls.append((method, path))
        if method == "GET" and path == "/session/s1":
            return httpx.Response(200, json={"id": "s1", **({"revert": self.revert} if self.revert else {})})
        if method == "GET" and path == "/session/s1/message":
            return httpx.Response(200, json=self.messages)
        if method == "POST" and path == "/session/s1/revert":
            self.revert = {"messageID": json.loads(request.content)["messageID"], "snapshot": "abc"}
            return httpx.Response(200, json={"id": "s1", "revert": self.revert, "summary": {"files": 2, "additions": 5, "deletions": 1}})
        if method == "POST" and path == "/session/s1/unrevert":
            self.revert = None
            return httpx.Response(200, json={"id": "s1"})
        if method == "DELETE" and path.startswith("/session/s1/message/"):
            mid = path.rsplit("/", 1)[1]
            self.messages = [m for m in self.messages if m["info"]["id"] != mid]
            return httpx.Response(200, json=True)
        return httpx.Response(404)


def client(engine):
    return httpx.AsyncClient(base_url="http://engine", transport=httpx.MockTransport(engine.handle))


HISTORY = [user("m1", 1000), reply("m2", 1100), user("m3", 2000), reply("m4", 2100), user("m5", 2200), reply("m6", 2300),
           user("m7", 3000), reply("m8", 3100)]


def test_turn_start_is_the_first_user_message_at_or_after_admission():
    assert S.turn_start(HISTORY, 1000) == "m1"
    assert S.turn_start(HISTORY, 1500) == "m3"            # the turn admitted at 1500 began with m3 (m5 is its retry)
    assert S.turn_start(HISTORY, 2050) == "m5"            # an assistant message never starts a turn
    assert S.turn_start(HISTORY, 3001) is None            # nothing of a later turn reached the worker
    assert S.turn_start([], 0) is None


def test_settle_drops_the_rewound_messages_once():
    engine = Engine(HISTORY, revert={"messageID": "m3"})
    dropped = asyncio.run(S.Sessions(client(engine)).settle("s1"))
    assert dropped == 6
    assert [m["info"]["id"] for m in engine.messages] == ["m1", "m2"]
    assert [c for c in engine.calls if c[0] == "DELETE"] == [("DELETE", f"/session/s1/message/m{i}") for i in range(3, 9)]


def test_settle_without_a_revert_touches_nothing():
    engine = Engine(HISTORY)
    assert asyncio.run(S.Sessions(client(engine)).settle("s1")) == 0
    assert engine.calls == [("GET", "/session/s1")]
    assert len(engine.messages) == 8


def test_settle_after_the_engine_already_cleaned_up():
    engine = Engine(HISTORY[:2], revert={"messageID": "m3"})
    assert asyncio.run(S.Sessions(client(engine)).settle("s1")) == 0
    assert not [c for c in engine.calls if c[0] == "DELETE"]


def test_revert_then_undo_round_trip():
    engine = Engine(HISTORY)
    sessions = S.Sessions(client(engine))
    info = asyncio.run(sessions.revert("s1", "m3"))
    assert info["revert"]["messageID"] == "m3" and info["summary"]["files"] == 2
    asyncio.run(sessions.unrevert("s1"))
    assert engine.revert is None
    assert asyncio.run(sessions.settle("s1")) == 0        # undone: the chat continues with everything kept
    assert len(engine.messages) == 8
