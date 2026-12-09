"""Offline tests for the Services health checks: no service is called."""
from bookr_analyst import service_checks as sc


def _check(check_id):
    return next(c for c in sc.CHECKS if c["id"] == check_id)


def test_notification_service_is_not_set_up_until_its_url_is():
    row = sc._run(_check("notifications"), {})
    assert row["status"] == "unset" and "NOTIFICATIONS_SERVICE_URL" in row["detail"]
    assert row["critical"] is False  # bookings still work while pushes and emails are down


def test_notification_service_health_page_is_checked(monkeypatch):
    urls = []
    monkeypatch.setattr(sc, "_get_json", lambda url, *a, **k: urls.append(url) or {"status": "ok"})
    row = sc._run(_check("notifications"), {"NOTIFICATIONS_SERVICE_URL": "https://notifications.example/"})
    assert urls == ["https://notifications.example/health"] and row["status"] == "up"
