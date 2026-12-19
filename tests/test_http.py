"""Test retry boundaries, credential safety, and incomplete downloads."""

from __future__ import annotations

import io
import ssl
import urllib.error
import urllib.parse
import urllib.request
from email.message import Message

import pytest

from census_etl.errors import AcquisitionError
from census_etl.http import (
    HttpClient,
    _CensusRedirectHandler,
    canonical_url,
    request_id,
)


class Response(io.BytesIO):
    """Provide a small HTTP response stream for deterministic transport tests."""

    def __init__(
        self,
        body: bytes = b'[["NAME"],["Example"]]',
        headers: dict[str, str] | None = None,
        status: int = 200,
        url: str = "https://api.census.gov/data/2024/acs/acs5",
    ) -> None:
        """Initialize a response with test-controlled bytes and headers.

        Args:
            body: Binary body to return.
            headers: HTTP response headers.
            status: HTTP status code.
            url: Final response URL.
        """
        super().__init__(body)
        self.headers = headers or {"Content-Type": "application/json"}
        self.status = status
        self.url = url


@pytest.mark.parametrize(
    "url",
    [
        "http://api.census.gov/data.json",
        "https://api.census.gov.evil.example/data.json",
        "https://evil.example/data.json",
        "https://user:password@api.census.gov/data.json",
        "https://api.census.gov:8443/data.json",
        "https://api.census.gov/data.json#fragment",
        "https://www2.census.gov/file name.txt",
        "https://www2.census.gov/données.txt",
        "file:///tmp/input.json",
    ],
)
def test_rejects_unapproved_sources(url: str) -> None:
    """Reject unauthorized endpoints before attempting a network connection."""
    with pytest.raises(AcquisitionError):
        canonical_url(url)


def test_request_identity_excludes_keys_and_query_order() -> None:
    """Use the same request identity across keys and parameter orderings."""
    first = (
        "https://api.census.gov/data/2024/acs/acs5?get=NAME&for=state%3A06&key=secret"
    )
    second = "https://api.census.gov/data/2024/acs/acs5?for=state%3A06&get=NAME"
    assert request_id(first) == request_id(second)
    assert "secret" not in canonical_url(first)
    assert "key=" not in canonical_url(first)


def test_authenticated_request_has_private_key_but_result_does_not() -> None:
    """Send the key only on the wire and exclude unsafe response headers."""
    calls = []

    def opener(request: urllib.request.Request, timeout: float) -> Response:
        """Capture an outgoing request and return a successful response."""
        calls.append(request.full_url)
        assert timeout == 30
        return Response(headers={"ETag": "v1", "Set-Cookie": "private-cookie"})

    result = HttpClient(api_key="test-secret", opener=opener).get(
        "https://api.census.gov/data/2024/acs/acs5",
        {"get": "NAME", "for": "state:06"},
        authenticate=True,
    )
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(calls[0]).query)["key"] == [
        "test-secret"
    ]
    assert "test-secret" not in repr(result)
    assert result.headers == {"etag": "v1"}
    assert result.attempts == 1


def test_metadata_request_does_not_send_configured_key() -> None:
    """Keep public metadata queries independent of API-key authentication."""
    calls = []

    def opener(request: urllib.request.Request, timeout: float) -> Response:
        """Capture a public request and return a response."""
        calls.append(request.full_url)
        return Response()

    HttpClient(api_key="test-secret", opener=opener).get(
        "https://api.census.gov/data.json?key=embedded-secret"
    )
    assert "secret" not in calls[0]
    assert "key=" not in calls[0]


def test_authentication_requires_a_key_before_networking() -> None:
    """Explain missing authentication without sending a doomed request."""
    with pytest.raises(AcquisitionError, match="API key is required"):
        HttpClient(opener=lambda *args, **kwargs: pytest.fail("network called")).get(
            "https://api.census.gov/data/2024/acs/acs5", authenticate=True
        )


def test_api_key_is_never_sent_to_bulk_host() -> None:
    """Reject authenticated bulk requests even though the host is official."""
    with pytest.raises(AcquisitionError, match="only sent to api.census.gov"):
        HttpClient(api_key="secret").get(
            "https://www2.census.gov/example.txt", authenticate=True
        )


def test_retries_transient_status_and_honors_bounded_retry_after() -> None:
    """Retry rate limits without allowing unbounded server-requested waits."""
    attempts = []
    delays = []
    headers = Message()
    headers["Retry-After"] = "9999"

    def opener(request: urllib.request.Request, timeout: float) -> Response:
        """Return one throttling error followed by a successful response."""
        attempts.append(request.full_url)
        if len(attempts) == 1:
            raise urllib.error.HTTPError(
                request.full_url, 429, "rate limited", headers, None
            )
        return Response()

    response = HttpClient(opener=opener, sleep=delays.append).get(
        "https://api.census.gov/data.json"
    )
    assert response.attempts == 2
    assert delays == [30.0]


def test_permanent_http_failure_does_not_retry_or_expose_key() -> None:
    """Show a safe permanent-error message without echoing the request URL."""
    calls = []

    def opener(request: urllib.request.Request, timeout: float) -> Response:
        """Return an authorization error with a deliberately unsafe message."""
        calls.append(request.full_url)
        raise urllib.error.HTTPError(
            request.full_url, 403, "test-secret rejected", Message(), None
        )

    with pytest.raises(AcquisitionError) as error:
        HttpClient(api_key="test-secret", opener=opener).get(
            "https://api.census.gov/data/2024/acs/acs5", authenticate=True
        )
    assert "test-secret" not in str(error.value)
    assert "403" in str(error.value)
    assert len(calls) == 1


def test_network_failures_stop_at_attempt_limit() -> None:
    """Bound timeout retries and sanitize an underlying exception message."""
    attempts = []
    delays = []

    def opener(request: urllib.request.Request, timeout: float) -> Response:
        """Raise a network failure containing the original private URL."""
        attempts.append(request.full_url)
        raise urllib.error.URLError(request.full_url)

    with pytest.raises(AcquisitionError) as error:
        HttpClient(api_key="test-secret", opener=opener, sleep=delays.append).get(
            "https://api.census.gov/data/2024/acs/acs5", authenticate=True
        )
    assert len(attempts) == 3
    assert delays == [1, 2]
    assert "test-secret" not in str(error.value)
    assert "3 attempt(s)" in str(error.value)


def test_certificate_failure_is_not_retried() -> None:
    """Keep TLS verification failures explicit and fail immediately."""
    calls = []

    def opener(request: urllib.request.Request, timeout: float) -> Response:
        """Fail with a certificate error wrapped by urllib."""
        calls.append(request)
        raise urllib.error.URLError(ssl.SSLCertVerificationError("invalid"))

    with pytest.raises(AcquisitionError, match="certificate verification failed"):
        HttpClient(opener=opener, sleep=lambda _: pytest.fail("retried")).get(
            "https://api.census.gov/data.json"
        )
    assert len(calls) == 1


@pytest.mark.parametrize("declared", [True, False])
def test_download_size_limit_applies_with_or_without_content_length(
    declared: bool,
) -> None:
    """Enforce size limits before download and while streaming a response."""
    headers = {"Content-Length": "5"} if declared else {}
    with pytest.raises(AcquisitionError, match="size limit"):
        HttpClient(
            max_response_bytes=3,
            opener=lambda *args, **kwargs: Response(b"12345", headers),
        ).get("https://api.census.gov/data.json")


def test_truncated_response_is_retried_and_never_returned() -> None:
    """Reject partial bytes rather than making them available to the archive."""
    calls = []

    def opener(request: urllib.request.Request, timeout: float) -> Response:
        """Return truncated content on every attempt."""
        calls.append(request)
        return Response(b"short", {"Content-Length": "10"})

    with pytest.raises(AcquisitionError, match="incomplete response"):
        HttpClient(opener=opener, sleep=lambda _: None).get(
            "https://api.census.gov/data.json"
        )
    assert len(calls) == 3


@pytest.mark.parametrize("content_type", ["text/html", "application/json"])
def test_html_key_pages_are_not_returned_as_success(content_type: str) -> None:
    """Detect HTTP 200 key-error pages without exposing their echoed secrets."""
    body = b"<html><title>Missing Key</title>test-secret</html>"
    client = HttpClient(
        api_key="test-secret",
        opener=lambda *args, **kwargs: Response(body, {"Content-Type": content_type}),
    )
    with pytest.raises(AcquisitionError) as error:
        client.get("https://api.census.gov/data/2024/acs/acs5", authenticate=True)
    assert "test-secret" not in str(error.value)
    assert "activated" in str(error.value)


@pytest.mark.parametrize(
    "target",
    [
        "https://www2.census.gov/file",
        "https://evil.example/file",
        "http://api.census.gov/file",
    ],
)
def test_redirect_policy_refuses_host_change_and_https_downgrade(target: str) -> None:
    """Prevent redirect forwarding of requests to a different origin."""
    request = urllib.request.Request("https://api.census.gov/data.json?key=secret")
    with pytest.raises(AcquisitionError):
        _CensusRedirectHandler().redirect_request(
            request, None, 302, "Found", {}, target
        )


def test_same_origin_https_redirect_is_allowed() -> None:
    """Allow an official same-origin relocation after validating its target."""
    request = urllib.request.Request("https://api.census.gov/data.json")
    result = _CensusRedirectHandler().redirect_request(
        request, None, 302, "Found", {}, "https://api.census.gov/updated.json"
    )
    assert result is not None
    assert result.full_url == "https://api.census.gov/updated.json"
