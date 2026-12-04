"""Reject Garmin API paths that climb out of the endpoint they were built for.

Tools interpolate caller-supplied IDs and dates straight into API paths
(``/nutrition-service/customFood/{food_id}``, ``.../activity/{activity_id}``,
both here and inside garminconnect). requests/urllib3 resolve ``.`` and ``..``
segments before sending, so an ID such as
``1/../../../activity-service/activity/123`` turns a confirmed custom-food
delete into a DELETE on an activity: any write reaches any endpoint of the
account, past the per-tool previews and confirmation gates. A prompt-injected
model only has to pass such an ID.

No legitimate Garmin path has a dot segment, so the guard refuses every path
that does, percent-encoded or not, before a request is built. It wraps the
garminconnect client's single request funnel, so library methods are covered
along with the tools' direct ``connectapi``/``put``/``post``/``delete`` calls.
"""

import functools
from urllib.parse import unquote

_DOT_SEGMENTS = frozenset({".", ".."})


class UnsafeApiPathError(ValueError):
    """An API path contains a dot segment and would resolve elsewhere."""


def check_api_path(path) -> None:
    """Raise UnsafeApiPathError when ``path`` contains a ``.``/``..`` segment.

    Only the part before ``?``/``#`` is checked. Backslashes count as
    separators and percent-encoding is undone repeatedly, so ``%2e%2e``,
    ``%252e%252e`` and ``..%2f`` are caught as well.
    """
    if not isinstance(path, str):
        return
    route = path.split("?", 1)[0].split("#", 1)[0]
    decoded = route
    for _ in range(4):
        once = unquote(decoded)
        if once == decoded:
            break
        decoded = once
    for candidate in (route, decoded):
        segments = candidate.replace("\\", "/").split("/")
        if any(segment in _DOT_SEGMENTS for segment in segments):
            raise UnsafeApiPathError(
                f"Refusing Garmin API path {path!r}: an ID or date argument "
                "contains '.' or '..' path segments, which would send the "
                "request to a different endpoint."
            )


def install(garmin) -> None:
    """Guard every request of a logged-in garminconnect ``Garmin`` instance.

    Safe to call more than once and on objects without the expected shape
    (mocks, other client versions): it then does nothing.
    """
    http_client = getattr(garmin, "client", None)
    run_request = getattr(http_client, "_run_request", None)
    if run_request is None or not callable(run_request):
        return
    if getattr(run_request, "_garmin_mcp_path_guard", False):
        return

    @functools.wraps(run_request)
    def guarded(method, path, *args, **kwargs):
        check_api_path(path)
        return run_request(method, path, *args, **kwargs)

    guarded._garmin_mcp_path_guard = True
    http_client._run_request = guarded
