from tests.conftest import ADMIN, make_user


def test_setup_only_once(client):
    assert client.get("/api/v1/auth/setup").json() == {"needs_setup": True}
    r = client.post("/api/v1/auth/setup", json=ADMIN)
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "admin"
    assert client.get("/api/v1/auth/setup").json() == {"needs_setup": False}
    r = client.post("/api/v1/auth/setup", json={**ADMIN, "email": "other@example.com"})
    assert r.status_code == 409


def test_login_and_me(client, admin_token):
    r = client.post("/api/v1/auth/login", json={"email": ADMIN["email"], "password": "wrong-password"})
    assert r.status_code == 401
    r = client.post("/api/v1/auth/login", json={"email": ADMIN["email"].upper(), "password": ADMIN["password"]})
    assert r.status_code == 200
    token = r.json()["access_token"]
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["email"] == ADMIN["email"]


def test_protected_endpoints_require_token(client):
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_refresh_rotation_and_reuse_detection(client):
    r = client.post("/api/v1/auth/setup", json=ADMIN)
    first_refresh = r.cookies.get("nexus_refresh")
    assert first_refresh
    r2 = client.post("/api/v1/auth/refresh")
    assert r2.status_code == 200
    second_refresh = r2.cookies.get("nexus_refresh")
    assert second_refresh and second_refresh != first_refresh
    # Re-using the rotated token revokes all sessions, including the newest one.
    client.cookies.clear()
    assert client.post("/api/v1/auth/refresh", headers={"Cookie": f"nexus_refresh={first_refresh}"}).status_code == 401
    client.cookies.clear()
    assert client.post("/api/v1/auth/refresh", headers={"Cookie": f"nexus_refresh={second_refresh}"}).status_code == 401


def test_logout_revokes_session(client):
    client.post("/api/v1/auth/setup", json=ADMIN)
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.post("/api/v1/auth/refresh").status_code == 401


def test_rbac_user_management(client, auth):
    viewer = make_user(client, auth, "viewer")
    assert client.get("/api/v1/users", headers=viewer).status_code == 403
    assert client.get("/api/v1/users", headers=auth).status_code == 200


def test_cannot_demote_last_admin(client, auth):
    me = client.get("/api/v1/auth/me", headers=auth).json()
    r = client.patch(f"/api/v1/users/{me['id']}", headers=auth, json={"role": "viewer"})
    assert r.status_code == 400


def test_password_policy_validation(client):
    r = client.post("/api/v1/auth/setup", json={**ADMIN, "password": "short"})
    assert r.status_code == 422


def test_audit_log_records_login(client, admin_token):
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models import AuditLog

    client.post("/api/v1/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]})
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditLog.action)))
    assert {"auth.setup", "auth.login"} <= actions
