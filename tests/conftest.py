import json
from threading import Thread
from wsgiref.simple_server import make_server

import pytest

from app.extensions import db
from app.factory import createApp
from app.models import Role, User
from app.services import generator
from common import PEOPLE, meaningOf


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    app = createApp()
    app.config["APIKEY"] = ""
    with app.app_context():
        db.create_all()
        for name, role in PEOPLE:
            user = User(name=name, email=f"{name}@example.com", role=role)
            user.setPassword("pw")
            db.session.add(user)
        db.session.commit()
    return app


@pytest.fixture
def busyApp(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/busy.db")
    app = createApp()
    app.config["APIKEY"] = ""
    with app.app_context():
        db.create_all()
        for name, role in [("learner", Role.LEARNER), ("designer", Role.DESIGNER)]:
            user = User(name=name, email=f"{name}@example.com", role=role)
            user.setPassword("pw")
            db.session.add(user)
        db.session.commit()
    return app


@pytest.fixture
def google(app, monkeypatch):
    def serve(environ, start):
        body = json.loads(environ["wsgi.input"].read(int(environ["CONTENT_LENGTH"])))
        path = environ["PATH_INFO"]
        server.asked.append((path, body))
        kind = "search" if path.endswith("gemini-embedding-2:batchEmbedContents") else "answer"
        if server.broken.get(kind, 10**9) <= sum(
            kind == "search" for p, _ in server.asked if "Embed" in p
        ):
            start(f"{server.code} Not Now", [("Content-Type", "application/json")])
            return [json.dumps({"error": {"code": server.code, "message": "slow down"}}).encode()]
        texts = [r["content"]["parts"][0]["text"] for r in body.get("requests", [])]
        if any(server.refuse(t) for t in texts):
            start("400 Bad Request", [("Content-Type", "application/json")])
            return [b'{"error": {"code": 400, "message": "not allowed"}}']
        start("200 OK", [("Content-Type", "application/json")])
        if kind == "search":
            return [
                json.dumps(
                    {
                        "embeddings": [
                            {"values": [] if "blank" in t else server.meaning(t)} for t in texts
                        ]
                    }
                ).encode()
            ]
        text = json.dumps(server.reply)
        return [
            json.dumps(
                {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]}
            ).encode()
        ]

    server = make_server("127.0.0.1", 0, serve)
    server.asked, server.broken, server.code, server.refuse = [], {}, 429, lambda text: False
    server.meaning = meaningOf
    server.reply = {"found": False, "answer": "", "quote": ""}
    Thread(target=server.serve_forever, daemon=True).start()
    limit = generator.RETRY.model_copy(
        update={"base_url": f"http://127.0.0.1:{server.server_port}"}
    )
    monkeypatch.setattr(generator, "RETRY", limit)
    app.config["APIKEY"] = "key"
    yield server
    server.shutdown()
