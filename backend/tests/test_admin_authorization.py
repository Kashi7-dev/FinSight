from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.dependencies import get_current_user, require_admin
from app.main import app
from app.models.user import User


def test_require_admin_accepts_admin_user():
    admin = User(role="ADMIN")

    assert require_admin(admin) is admin


def test_require_admin_rejects_regular_user():
    user = User(role="USER")

    try:
        require_admin(user)
    except HTTPException as exc:
        assert exc.status_code == 403
        assert exc.detail == "Administrator privileges required"
    else:
        raise AssertionError("A regular user was allowed into an admin dependency")


def test_admin_route_rejects_regular_user(monkeypatch):
    monkeypatch.setitem(
        app.dependency_overrides,
        get_current_user,
        lambda: User(role="USER"),
    )

    with TestClient(app) as client:
        response = client.get("/api/v1/admin/sources")

    assert response.status_code == 403
    assert response.json()["detail"] == "Administrator privileges required"