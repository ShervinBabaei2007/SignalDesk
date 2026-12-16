"""Private accounts: email/password sign-in, Google OAuth and per-account isolation."""

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_test_dir = tempfile.mkdtemp()
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_test_dir}/test.db")
os.environ["INGEST_INTERVAL_MINUTES"] = "0"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import accounts, config, ingestion, netguard, story_index, workspace  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Article, Feed, User, Watch  # noqa: E402
from app.seed_data import seed_if_empty  # noqa: E402

Base.metadata.create_all(bind=engine)
with SessionLocal() as _db:
    seed_if_empty(_db, live=False)

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean_accounts(monkeypatch):
    """Enable accounts with a test secret and clean up account rows after each test."""
    monkeypatch.setattr(config, "SESSION_SECRET", "test-secret")
    monkeypatch.setattr(config, "API_TOKEN", "owner-token")
    monkeypatch.setattr(config, "AUTH_SECRET", "")
    monkeypatch.setattr(workspace, "creations", workspace.RateLimiter(1000))
    monkeypatch.setattr(netguard, "check_url", lambda url: None)  # tests do not touch DNS
    story_index.reset_cache()
    yield
    with SessionLocal() as db:
        users = db.query(User).all()
        for user in users:
            workspace.reset(db, user.workspace_id)
            db.delete(user)
        db.commit()


def register(email: str, password: str = "password123", name: str | None = "Test User") -> dict:
    """Create an account and return its response body."""
    res = client.post("/api/auth/register", json={"email": email, "password": password, "name": name})
    assert res.status_code == 201, res.text
    return res.json()


def auth(body: dict) -> dict:
    """Headers that act as the account."""
    return {"X-API-Key": body["token"]}


# --------------------------------------------------------------------------- #
# Email/password accounts and sessions
# --------------------------------------------------------------------------- #

def test_register_login_me_and_isolated_workspace():
    """An account can register, sign in, read its profile and owns a private workspace id."""
    body = register("alice@example.com")
    assert body["token"].startswith("acct.")
    assert body["user"]["email"] == "alice@example.com"
    assert body["user"]["workspace_id"]

    me = client.get("/api/auth/me", headers=auth(body))
    assert me.status_code == 200 and me.json()["user"]["email"] == "alice@example.com"

    assert client.post("/api/auth/register", json={"email": "alice@example.com", "password": "password123"}).status_code == 409
    assert client.post("/api/auth/login", json={"email": "alice@example.com", "password": "wrongpass"}).status_code == 401
    login = client.post("/api/auth/login", json={"email": "ALICE@example.com", "password": "password123"})
    assert login.status_code == 200 and login.json()["user"]["id"] == body["user"]["id"]
    assert client.get("/api/auth/me").status_code == 401


def test_account_rejects_bad_email_and_short_password():
    """Malformed emails and short passwords are validation errors, not accounts."""
    assert client.post("/api/auth/register", json={"email": "not-an-email", "password": "password123"}).status_code == 422
    assert client.post("/api/auth/register", json={"email": "short@example.com", "password": "123"}).status_code == 422


def test_tampered_or_expired_account_tokens_are_rejected():
    """A forged or expired account token never verifies."""
    body = register("token@example.com")
    token = body["token"]
    assert accounts.verify(token)
    assert accounts.verify(token + "x") is None
    expired = accounts.issue(accounts.resolve_user(token), now=1)
    assert accounts.verify(expired) is None


def test_two_accounts_do_not_see_each_others_feeds_or_watches():
    """Private accounts isolate feeds and watchlists from each other and from guests."""
    a, b = register("a@example.com"), register("b@example.com")
    assert client.post("/api/feeds", headers=auth(a), json={"name": "Alice Feed", "url": "https://alice.example/rss"}).status_code == 201
    assert client.post("/api/feeds", headers=auth(b), json={"name": "Bob Feed", "url": "https://bob.example/rss"}).status_code == 201
    a_names = {f["name"] for f in client.get("/api/feeds", headers=auth(a)).json()}
    b_names = {f["name"] for f in client.get("/api/feeds", headers=auth(b)).json()}
    guest_names = {f["name"] for f in client.get("/api/feeds").json()}
    assert "Alice Feed" in a_names and "Bob Feed" not in a_names
    assert "Bob Feed" in b_names and "Alice Feed" not in b_names
    assert "Alice Feed" not in guest_names and "Bob Feed" not in guest_names

    assert client.post("/api/watches", headers=auth(a), json={"term": "alice", "min_outlets": 2}).status_code == 201
    assert [w["term"] for w in client.get("/api/watches", headers=auth(b)).json()] == []
    # The owner-only defaults endpoint still refuses an account session.
    assert client.post("/api/feeds/defaults", headers=auth(a)).status_code == 401


def test_account_articles_are_private_and_survive_guest_workspace_expiry():
    """Ingested account articles stay private, and account rows are never purged by guest TTL."""
    a, b = register("private-a@example.com"), register("private-b@example.com")
    client.post("/api/feeds", headers=auth(a), json={"name": "Private Feed", "url": "https://private-a.example/rss"})

    from types import SimpleNamespace
    entry = SimpleNamespace(title="Private account story about markets", link="https://private-a.example/1",
                            summary="Markets moved today.", published_parsed=None, updated_parsed=None)
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(ingestion.netguard, "fetch", lambda url, **kw: SimpleNamespace(content=b""))
    monkeypatch.setattr(ingestion.feedparser, "parse", lambda arg: SimpleNamespace(entries=[entry]))
    try:
        res = client.post("/api/ingest", headers=auth(a))
        assert res.status_code == 200 and res.json()["added"] == 1
    finally:
        monkeypatch.undo()

    def urls(body):
        """URLs visible to an account."""
        return {i["url"] for i in client.get("/api/articles?limit=100", headers=auth(body)).json()["items"]}

    assert "https://private-a.example/1" in urls(a)
    assert "https://private-a.example/1" not in urls(b)
    assert "https://private-a.example/1" not in {i["url"] for i in client.get("/api/articles?limit=100").json()["items"]}

    with SessionLocal() as db:
        later = datetime.now(timezone.utc) + timedelta(days=config.WORKSPACE_TTL_DAYS + 5)
        workspace.purge_expired(db, now=later)
        user = db.query(User).filter(User.email == "private-a@example.com").one()
        db.info["workspace"] = user.workspace_id  # scope the ORM selects to the account's own rows
        assert db.query(Feed).filter(Feed.workspace_id == user.workspace_id).count() == 1
        assert db.query(Article).filter(Article.workspace_id == user.workspace_id).count() == 1


def test_sign_out_and_delete_account():
    """Logging out clears the cookie; deleting an account removes its workspace data."""
    body = register("delete-me@example.com")
    assert client.post("/api/auth/logout").status_code == 204
    res = client.delete("/api/auth/account", headers=auth(body))
    assert res.status_code == 204
    assert client.get("/api/auth/me", headers=auth(body)).status_code == 401
    with SessionLocal() as db:
        assert db.query(User).filter(User.email == "delete-me@example.com").count() == 0


# --------------------------------------------------------------------------- #
# Google OAuth
# --------------------------------------------------------------------------- #

def test_google_oauth_flow_creates_an_account_and_sets_a_session_cookie(monkeypatch):
    """The Google callback exchanges the code, creates the account and signs the browser in."""
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "client-secret")

    start = client.get("/api/auth/google", follow_redirects=False)
    assert start.status_code == 302
    location = start.headers["location"]
    assert location.startswith(accounts.GOOGLE_AUTH_URL)
    query = parse_qs(urlparse(location).query)
    assert query["client_id"] == ["client-id"]
    assert query["state"][0]

    monkeypatch.setattr(accounts, "exchange_google_code",
                        lambda code, redirect_uri: {"sub": "g-123", "email": "google@example.com",
                                                    "name": "Google User", "picture": "https://pic.example/a.png"})
    done = client.get("/api/auth/google/callback", params={"code": "abc", "state": query["state"][0]},
                      follow_redirects=False)
    assert done.status_code == 303
    assert done.headers["location"].endswith("/auth/complete")
    assert accounts.SESSION_COOKIE in done.headers.get("set-cookie", "")

    me = client.get("/api/auth/me")  # authenticated by the cookie
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "google@example.com"
    assert me.json()["user"]["name"] == "Google User"

    # A second Google login reuses the same account instead of creating another.
    again = client.get("/api/auth/google", follow_redirects=False)
    state = parse_qs(urlparse(again.headers["location"]).query)["state"][0]
    client.get("/api/auth/google/callback", params={"code": "def", "state": state}, follow_redirects=False)
    with SessionLocal() as db:
        assert db.query(User).filter(User.email == "google@example.com").count() == 1


def test_google_oauth_is_unavailable_without_credentials_and_rejects_bad_state(monkeypatch):
    """Without credentials Google OAuth returns 404; a bad state redirects back with an error."""
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "")
    assert client.get("/api/auth/google", follow_redirects=False).status_code == 404

    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "client-secret")
    bad = client.get("/api/auth/google/callback", params={"code": "x", "state": "forged"},
                     follow_redirects=False)
    assert bad.status_code == 303 and "auth_error=google" in bad.headers["location"]
