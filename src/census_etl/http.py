"""Fetch official Census resources without exposing authentication secrets.

The transport uses the Python standard library. It limits response sizes,
retries transient failures, and keeps credential-free URLs in every result.
"""

from __future__ import annotations

import hashlib
import http.client
import math
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from census_etl.errors import AcquisitionError

ALLOWED_HOSTS = frozenset({"api.census.gov", "www2.census.gov"})
SECRET_FIELDS = frozenset(
    {"key", "api_key", "apikey", "token", "access_token", "password"}
)
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_SAFE_HEADERS = frozenset(
    {"content-type", "content-length", "etag", "last-modified", "date"}
)


def canonical_url(url: str, params: Mapping[str, str | int] | None = None) -> str:
    """Return a validated, credential-free official Census URL.

    Query parameters are sorted so that equivalent parameter orderings share
    a cache key. Secret query parameters are removed. Credentials embedded in
    the authority, nondefault ports, fragments, and non-Census hosts are refused.

    Args:
        url: Absolute HTTPS URL on an allowed Census host.
        params: Additional query parameters. Existing parameters with the same
            name are replaced.

    Returns:
        The normalized URL with authentication values removed.

    Raises:
        AcquisitionError: The URL or parameters violate the transport policy.
    """
    try:
        parsed = urllib.parse.urlsplit(url)
        if (
            parsed.scheme.lower() != "https"
            or parsed.hostname not in ALLOWED_HOSTS
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
            or parsed.fragment
            or any(ord(char) <= 32 or ord(char) >= 127 for char in url)
        ):
            raise ValueError("Invalid Census URL")
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if params:
            if any(not isinstance(key, str) for key in params):
                raise ValueError("Invalid parameter name")
            query = [(key, value) for key, value in query if key not in params]
            query.extend((key, str(value)) for key, value in params.items())
        query = sorted(
            (key, value) for key, value in query if key.lower() not in SECRET_FIELDS
        )
        return urllib.parse.urlunsplit(
            (
                "https",
                parsed.hostname,
                parsed.path or "/",
                urllib.parse.urlencode(query),
                "",
            )
        )
    except (TypeError, ValueError, AttributeError):
        raise AcquisitionError(
            "Use an HTTPS URL on api.census.gov or www2.census.gov, without "
            "embedded credentials, fragments, or a custom port. Percent-encode "
            "spaces and non-ASCII URL characters."
        ) from None


def request_id(url: str, params: Mapping[str, str | int] | None = None) -> str:
    """Return the SHA-256 identity of a credential-free request.

    Args:
        url: Official Census resource URL.
        params: Additional query parameters.

    Returns:
        A lowercase hexadecimal request identifier.

    Raises:
        AcquisitionError: The URL is not an allowed official resource.
    """
    return hashlib.sha256(canonical_url(url, params).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class HttpResponse:
    """An acquired response with safe request metadata.

    Attributes:
        body: Original response body bytes, with no JSON transformation.
        headers: Selected lowercase, noncredential response headers.
        status: Successful HTTP status code.
        url: Credential-free canonical URL of the original request.
        attempts: Number of network attempts made for this response.
        fetched_at: UTC retrieval timestamp in ISO 8601 format.
    """

    body: bytes
    headers: dict[str, str]
    status: int
    url: str
    attempts: int
    fetched_at: str


class _CensusRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Permit redirects only within the original approved HTTPS origin."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Validate a redirect before forwarding the request.

        Args:
            req: Original request, possibly containing a private API key.
            fp: Response stream supplied by urllib.
            code: Redirect status code.
            msg: Response status message.
            headers: Response headers supplied by urllib.
            newurl: Redirect destination proposed by the server.

        Returns:
            The redirected request constructed by urllib.

        Raises:
            AcquisitionError: The redirect changes the approved HTTPS origin.
        """
        canonical_url(newurl)
        source = urllib.parse.urlsplit(req.full_url)
        target = urllib.parse.urlsplit(newurl)
        if source.hostname != target.hostname:
            raise AcquisitionError("Refused a redirect to another Census host.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HttpClient:
    """Download public Census resources with bounded retry behavior.

    Attributes:
        timeout: Socket timeout in seconds for each attempt.
        max_attempts: Maximum attempts, including the first request.
        backoff_seconds: Base exponential delay between retry attempts.
        max_response_bytes: Maximum accepted response size in bytes.
    """

    def __init__(
        self,
        timeout: float = 30,
        max_attempts: int = 3,
        backoff_seconds: float = 1,
        max_response_bytes: int = 30_000_000,
        api_key: str | None = None,
        *,
        opener: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Initialize the transport and its optional test dependencies.

        Args:
            timeout: Positive socket timeout, in seconds.
            max_attempts: Number of attempts from 1 through 10.
            backoff_seconds: Nonnegative exponential retry delay.
            max_response_bytes: Positive maximum body size in bytes.
            api_key: Client-owned Census API key. It is never returned or logged.
            opener: Optional replacement for an opener's ``open`` method.
            sleep: Optional replacement for ``time.sleep``.

        Raises:
            ValueError: A transport limit is invalid.
        """
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a positive finite number")
        if (
            isinstance(max_attempts, bool)
            or not isinstance(max_attempts, int)
            or not 1 <= max_attempts <= 10
        ):
            raise ValueError("max_attempts must be between 1 and 10")
        if not math.isfinite(backoff_seconds) or backoff_seconds < 0:
            raise ValueError("backoff_seconds must be finite and nonnegative")
        if (
            isinstance(max_response_bytes, bool)
            or not isinstance(max_response_bytes, int)
            or max_response_bytes <= 0
        ):
            raise ValueError("max_response_bytes must be a positive integer")
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self.max_response_bytes = max_response_bytes
        self._api_key = api_key.strip() if api_key else None
        self._open = (
            opener or urllib.request.build_opener(_CensusRedirectHandler()).open
        )
        self._sleep = sleep

    def get(
        self,
        url: str,
        params: Mapping[str, str | int] | None = None,
        authenticate: bool = False,
    ) -> HttpResponse:
        """Download a resource and preserve the original response bytes.

        Args:
            url: Official Census resource URL.
            params: Query parameters. Credential parameters are discarded.
            authenticate: Whether to append the configured Census API key.

        Returns:
            Response body and credential-free retrieval metadata.

        Raises:
            AcquisitionError: Authentication is missing, a response is too
                large, the URL is unsafe, or all allowed attempts fail.
        """
        public_url = canonical_url(url, params)
        actual_url = public_url
        if authenticate:
            if urllib.parse.urlsplit(public_url).hostname != "api.census.gov":
                raise AcquisitionError("API keys are only sent to api.census.gov.")
            if not self._api_key:
                raise AcquisitionError(
                    "A Census API key is required for data queries. Set the "
                    "configured API-key environment variable and retry."
                )
            separator = "&" if urllib.parse.urlsplit(public_url).query else "?"
            actual_url += separator + urllib.parse.urlencode({"key": self._api_key})
        request = urllib.request.Request(
            actual_url,
            headers={
                "User-Agent": "CensusETL-M3/1.0.0 (Python standard library transport)",
                "Accept": "application/json, text/plain, */*",
                "Accept-Encoding": "identity",
            },
            method="GET",
        )
        failure = "Network request failed."
        for attempt in range(1, self.max_attempts + 1):
            retry_after = None
            try:
                with self._open(request, timeout=self.timeout) as response:
                    status = int(response.status)
                    if status in RETRY_STATUSES:
                        raise urllib.error.HTTPError(
                            actual_url,
                            status,
                            "Transient HTTP failure",
                            response.headers,
                            None,
                        )
                    if status < 200 or status >= 300:
                        raise AcquisitionError(
                            f"Census returned HTTP {status}; request was not accepted."
                        )
                    response_url = getattr(response, "url", public_url)
                    if response_url:
                        canonical_url(response_url)
                        if (
                            urllib.parse.urlsplit(response_url).hostname
                            != urllib.parse.urlsplit(public_url).hostname
                        ):
                            raise AcquisitionError(
                                "Refused a response from a different Census host."
                            )
                    headers = {
                        key.lower(): str(value)
                        for key, value in response.headers.items()
                        if key.lower() in _SAFE_HEADERS
                    }
                    length = headers.get("content-length")
                    if length is not None:
                        try:
                            stated_length = int(length)
                        except ValueError:
                            raise AcquisitionError(
                                "Census returned an invalid Content-Length header."
                            ) from None
                        if stated_length < 0:
                            raise AcquisitionError(
                                "Census returned a negative Content-Length header."
                            )
                        if stated_length > self.max_response_bytes:
                            raise AcquisitionError(
                                "Response exceeds the configured download size limit."
                            )
                    body = self._read_body(response)
                    if length is not None and len(body) != int(length):
                        raise http.client.IncompleteRead(body, int(length))
                    if authenticate and (
                        "text/html" in headers.get("content-type", "").lower()
                        or body.lstrip().startswith(b"<")
                    ):
                        raise AcquisitionError(
                            "Census returned an HTML sign-in or API-key response "
                            "instead of data. Check that your Census API key is "
                            "activated and set in the configured environment variable."
                        )
                    return HttpResponse(
                        body=body,
                        headers=headers,
                        status=status,
                        url=public_url,
                        attempts=attempt,
                        fetched_at=datetime.now(timezone.utc).isoformat(),
                    )
            except urllib.error.HTTPError as exc:
                status = exc.code
                if status not in RETRY_STATUSES:
                    hint = (
                        " Check your Census API key."
                        if status in {401, 403}
                        else " Check the dataset, variables, and geography."
                    )
                    exc.close()
                    raise AcquisitionError(
                        f"Census returned HTTP {status}.{hint}"
                    ) from None
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                failure = f"Census returned HTTP {status}."
                exc.close()
            except ssl.SSLCertVerificationError:
                raise AcquisitionError(
                    "HTTPS certificate verification failed. Check your trust store "
                    "or network proxy; certificate verification remains enabled."
                ) from None
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, ssl.SSLCertVerificationError):
                    raise AcquisitionError(
                        "HTTPS certificate verification failed. Check your trust "
                        "store or network proxy; verification remains enabled."
                    ) from None
                failure = "Census network request failed. Check network access."
            except http.client.IncompleteRead:
                failure = "Census returned an incomplete response body."
            except (http.client.HTTPException, UnicodeError):
                raise AcquisitionError(
                    "The Census request or response was not valid HTTP. Check "
                    "the configured URL and any network proxy."
                ) from None
            except (TimeoutError, socket.timeout, ConnectionError, OSError):
                failure = "Census network request failed or timed out."
            if attempt < self.max_attempts:
                self._sleep(self._retry_delay(attempt, retry_after))
        raise AcquisitionError(
            f"{failure} Failed after {self.max_attempts} attempt(s)."
        )

    def _read_body(self, response: Any) -> bytes:
        """Read a stream while enforcing the configured byte limit.

        Args:
            response: A binary HTTP response stream.

        Returns:
            Complete original response bytes.

        Raises:
            AcquisitionError: The stream exceeds the configured limit.
        """
        chunks = []
        total = 0
        while True:
            chunk = response.read(min(65536, self.max_response_bytes - total + 1))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > self.max_response_bytes:
                raise AcquisitionError(
                    "Response exceeds the configured download size limit."
                )
        return b"".join(chunks)

    def _retry_delay(self, attempt: int, retry_after: str | None) -> float:
        """Calculate a retry delay capped at 30 seconds.

        Args:
            attempt: Attempt number that has just failed.
            retry_after: Optional HTTP Retry-After header.

        Returns:
            Nonnegative delay in seconds.
        """
        delay = self.backoff_seconds * 2 ** (attempt - 1)
        if retry_after:
            try:
                proposed = float(retry_after)
            except (TypeError, ValueError):
                try:
                    target = parsedate_to_datetime(retry_after)
                    if target.tzinfo is None:
                        target = target.replace(tzinfo=timezone.utc)
                    proposed = (target - datetime.now(timezone.utc)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    proposed = delay
            if math.isfinite(proposed):
                delay = max(delay, proposed)
        return min(30.0, max(0.0, delay))
