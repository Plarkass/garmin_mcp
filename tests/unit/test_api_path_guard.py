"""Dot segments in Garmin API paths are refused before any request is sent.

requests/urllib3 resolve ``..`` client-side, so an ID like
``1/../../../activity-service/activity/123`` would otherwise turn a custom-food
delete into an activity delete.
"""

from unittest.mock import Mock

import pytest
import requests
from garminconnect import Garmin

from garmin_mcp import _PendingGarminClient, api_path_guard
from garmin_mcp.api_path_guard import UnsafeApiPathError, check_api_path

TRAVERSAL_ID = "1/../../../activity-service/activity/123"


def test_requests_really_resolves_dot_segments():
    # Documents why the guard exists: the server never sees the '..'.
    url = f"https://connectapi.garmin.com/nutrition-service/customFood/{TRAVERSAL_ID}"
    prepared = requests.Request("DELETE", url).prepare()
    assert prepared.url == "https://connectapi.garmin.com/activity-service/activity/123"


@pytest.mark.parametrize(
    "path",
    [
        f"/nutrition-service/customFood/{TRAVERSAL_ID}",
        "/nutrition-service/food/logs/..",
        "activity-service/activity/./1",
        "/a/%2e%2e/b",
        "/a/%2E%2e/b",
        "/a/%252e%252e/b",
        "/a/..%2fb/../c",
        "/a/..\\b",
        "/a\\..\\b",
    ],
)
def test_dot_segments_are_refused(path):
    with pytest.raises(UnsafeApiPathError, match="different endpoint"):
        check_api_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "/nutrition-service/customFood/12345",
        "/activity-service/activity/21234567890",
        "workout-service/fbt-adaptive/4e3f1c2a-0b9d-4f3c-9a5e-1b2c3d4e5f60",
        "/usersummary-service/stats/daily/2026-12-01/2026-12-04",
        "/nutrition-service/food/logs/2026-12-04",
        "/course-service/course/import",
        "/activitylist-service/activities/search/activities?start=0&limit=20",
        "/a/b?redirect=../x",  # query strings are not path segments
        "/file.v1.json",
        "/a/...",
    ],
)
def test_ordinary_paths_pass(path):
    check_api_path(path)


def test_installed_guard_blocks_real_client_writes_before_sending():
    garmin = Garmin()
    sent = Mock()
    garmin.client._fresh_api_session = Mock(return_value=Mock(request=sent))
    api_path_guard.install(garmin)

    with pytest.raises(UnsafeApiPathError):
        garmin.client.delete(
            "connectapi", f"/nutrition-service/customFood/{TRAVERSAL_ID}", api=True
        )
    with pytest.raises(UnsafeApiPathError):
        garmin.client.connectapi("/a/%2e%2e/b")

    sent.assert_not_called()


def test_installed_guard_lets_ordinary_requests_through():
    garmin = Garmin()
    response = Mock(status_code=200)
    response.json.return_value = {"ok": True}
    session = Mock()
    session.request.return_value = response
    garmin.client._fresh_api_session = Mock(return_value=session)
    garmin.client.get_api_headers = Mock(return_value={})
    api_path_guard.install(garmin)

    assert garmin.client.connectapi("/nutrition-service/customFood/12345") == {"ok": True}
    method, url = session.request.call_args.args
    assert (method, url) == ("GET", "https://connectapi.garmin.com/nutrition-service/customFood/12345")


def test_install_is_idempotent_and_ignores_foreign_objects():
    garmin = Garmin()
    api_path_guard.install(garmin)
    first = garmin.client._run_request
    api_path_guard.install(garmin)
    assert garmin.client._run_request is first

    api_path_guard.install(object())  # no .client: nothing to do
    api_path_guard.install(Mock(client=Mock(_run_request=None)))


def test_background_login_installs_the_guard():
    garmin = Garmin()
    pending = _PendingGarminClient(timeout=5.0).start(lambda: garmin)
    pending._ready.wait(5.0)

    assert pending.login_state() == "ready"
    assert getattr(garmin.client._run_request, "_garmin_mcp_path_guard", False)
