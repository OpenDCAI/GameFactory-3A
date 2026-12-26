"""
models/common/cloud_api.py

Shared plumbing for closed-source ("cloud API") model wrappers — the part of
Tripo / Meshy / Rodin / ElevenLabs / Kling wrappers that is identical no matter
what the provider generates.

Contract: `agent_skills/develop_harness/api_model_require.md` R9.
This module owns R9.6 (submit → poll → download behind a blocking call),
R9.7 (API key from the environment, at call time), R9.8 (response cache, so a
re-run is not re-billed) and R9.9 (retry with backoff, retryable vs. terminal).

It knows nothing about 3D, audio or video — only HTTP, money and failure modes.

Dependencies: stdlib at import time; `requests` is imported lazily on first use
so `test/harness/smoke.py` keeps working on a machine that does not have it.

Usage:
    from models.common import cloud_api

    key = cloud_api.require_api_key(None, "TRIPO_API_KEY",
                                    "https://platform.tripo3d.ai/api-keys")
    client = cloud_api.CloudAPIClient("https://openapi.tripo3d.ai/v3", key)
    data = client.request("POST", "/generation/text-to-model", json={...})
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())

#: HTTP statuses worth retrying — transient by nature.
RETRYABLE_STATUS: frozenset[int] = frozenset({408, 409, 425, 429, 500, 502, 503, 504})

#: HTTP statuses that will never succeed on retry: bad request, auth, quota.
TERMINAL_STATUS: frozenset[int] = frozenset({400, 401, 402, 403, 404, 405, 413, 415, 422})


# ── Errors ────────────────────────────────────────────────────────────────────


class CloudAPIError(RuntimeError):
    """
    Base class for every cloud-API failure.

    Attributes:
        status:   HTTP status code, when the failure came from a response.
        task_id:  Provider task id, when one had already been created — keep it,
                  a timed-out task usually finishes anyway and can be fetched
                  later (`api_model_require.md` R9.6).
        payload:  Decoded response body, truncated for readability.
    """

    retryable = False

    def __init__(self, message: str, *, status: Optional[int] = None,
                 task_id: Optional[str] = None, payload: Any = None):
        super().__init__(message)
        self.status = status
        self.task_id = task_id
        self.payload = payload


class CloudAPIAuthError(CloudAPIError):
    """401 / 403 — the key is missing, wrong, or lacks the entitlement."""


class CloudAPIQuotaError(CloudAPIError):
    """402 or a provider-specific "insufficient credits" body. Terminal."""


class CloudAPIRequestError(CloudAPIError):
    """400 / 404 / 422 — the request itself is wrong. Terminal."""


class CloudAPIServerError(CloudAPIError):
    """5xx and connection-level failures. Retryable."""

    retryable = True


class CloudAPIRateLimitError(CloudAPIServerError):
    """429 — retryable, honour `Retry-After` when present."""


class CloudTaskFailed(CloudAPIError):
    """The provider accepted the task and then reported failure."""


class CloudTaskTimeout(CloudAPIError):
    """The task did not reach a terminal state within `timeout` seconds."""


# ── Credentials ───────────────────────────────────────────────────────────────


def require_api_key(value: Optional[str], env_var: str, signup_url: str,
                    *, who: str = "This model") -> str:
    """
    Resolve an API key, failing fast with an actionable message (R1.6 / R9.7).

    Args:
        value:      Explicit key passed to the constructor, or None.
        env_var:    Environment variable to fall back to.
        signup_url: Where a human gets a key.
        who:        Name used in the error message.

    Returns:
        The key.

    Raises:
        CloudAPIAuthError: no key available.
    """
    key = value or os.environ.get(env_var)
    if key:
        return key.strip()
    raise CloudAPIAuthError(
        f"{who} needs an API key and none was found.\n"
        f"  1. get one at {signup_url}\n"
        f"  2. export {env_var}=<your key>          # never commit it\n"
        f"     (or pass api_key=... to the constructor)"
    )


def redact(key: Optional[str]) -> str:
    """Key fingerprint safe to put in a log line or `meta.json`."""
    if not key:
        return "<unset>"
    return f"{key[:4]}…{key[-2:]} (len {len(key)})"


# ── HTTP ──────────────────────────────────────────────────────────────────────


def _requests():
    """Import `requests` lazily with an actionable message (R1.5 / R1.6)."""
    try:
        import requests  # noqa: PLC0415
    except ImportError as e:  # pragma: no cover - environment dependent
        raise ImportError(
            "Cloud-API model wrappers need the `requests` package:\n"
            "    bash scripts/asset_env_setup/cloud_api_install.sh\n"
            "    # or simply: python -m pip install requests\n"
            "(only needed for the API backends; the local-weight models and "
            "test/harness/smoke.py do not import it.)"
        ) from e
    return requests


def _truncate(payload: Any, limit: int = 600) -> Any:
    text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
    return text if len(text) <= limit else text[:limit] + f"… (+{len(text) - limit} chars)"


def classify_http_error(status: int, body: Any, *,
                        task_id: Optional[str] = None) -> CloudAPIError:
    """
    Map an HTTP status onto the right exception class (R9.9).

    The body is inspected too: providers happily answer 200/400 with a
    "not enough credits" payload, which must not be retried.
    """
    text = _truncate(body)
    low = str(text).lower()
    # Providers phrase "you are out of money" in prose, and the status code alone
    # does not distinguish it from a bad key: Tripo answers **403** with
    # "You don't have enough credit to create this task". Matching the body first
    # is what keeps "wrong key" and "no money" apart for the caller.
    if any(s in low for s in ("insufficient", "enough credit", "enough credits",
                              "out of credit", "purchase more credit",
                              "quota exceeded", "no credits", "balance")):
        return CloudAPIQuotaError(
            f"HTTP {status}: out of credits — {text}", status=status,
            task_id=task_id, payload=body)
    if status in (401, 403):
        return CloudAPIAuthError(
            f"HTTP {status}: authentication rejected — {text}", status=status,
            task_id=task_id, payload=body)
    if status == 402:
        return CloudAPIQuotaError(
            f"HTTP {status}: payment required — {text}", status=status,
            task_id=task_id, payload=body)
    if status == 429:
        return CloudAPIRateLimitError(
            f"HTTP {status}: rate limited — {text}", status=status,
            task_id=task_id, payload=body)
    if status in TERMINAL_STATUS:
        return CloudAPIRequestError(
            f"HTTP {status}: request rejected — {text}", status=status,
            task_id=task_id, payload=body)
    if status in RETRYABLE_STATUS or status >= 500:
        return CloudAPIServerError(
            f"HTTP {status}: server error — {text}", status=status,
            task_id=task_id, payload=body)
    return CloudAPIError(
        f"HTTP {status}: unexpected response — {text}", status=status,
        task_id=task_id, payload=body)


def remaining_time(deadline: float) -> float:
    """Shared monotonic budget across calls, retries and polling."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CloudTaskTimeout("Cloud task deadline reached")
    return remaining


class CloudAPIClient:
    """
    Thin retrying HTTP client for one provider.

    Args:
        base_url:     Root of the API, without a trailing slash.
        api_key:      Bearer token.
        timeout:      Per-request socket timeout in seconds (not the task timeout).
        max_retries:  Extra attempts after the first one, for retryable failures.
        backoff:      Base of the exponential backoff, seconds.
        auth_header:  Header name / value template, for providers that do not
                      use `Authorization: Bearer <key>`.
        user_agent:   Sent as-is; helps providers attribute traffic.
        redact_errors: Omit URLs, provider bodies and transport details from errors and retry logs.
        allow_redirects: Whether requests may follow redirects.
        deadline: Optional absolute monotonic cutoff for requests and backoff.
        error_classifier: Provider-specific mapping for non-success HTTP responses.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: int = 60,
        max_retries: int = 3,
        backoff: float = 1.5,
        auth_header: str = "Authorization",
        auth_template: str = "Bearer {key}",
        user_agent: str = "3AGameFactory/0.1 (+https://github.com/OpenDCAI/GameFactory-3A)",
        redact_errors: bool = False,
        allow_redirects: bool = True,
        deadline: Optional[float] = None,
        error_classifier: Callable[[int, Any], CloudAPIError] = classify_http_error,
    ):
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.auth_header = auth_header
        self.auth_template = auth_template
        self.user_agent = user_agent
        self.redact_errors = redact_errors
        self.allow_redirects = allow_redirects
        self.deadline = deadline
        self.error_classifier = error_classifier
        self._session = None

    # -- session ---------------------------------------------------------------

    @property
    def session(self):
        """Lazily created `requests.Session` (kept alive across polls)."""
        if self._session is None:
            requests = _requests()
            self._session = requests.Session()
            self._session.headers.update({
                self.auth_header: self.auth_template.format(key=self._api_key),
                "User-Agent": self.user_agent,
            })
        return self._session

    def close(self) -> None:
        """Idempotent — safe after a failed construction and safe to call twice."""
        if self._session is not None:
            try:
                self._session.close()
            finally:
                self._session = None

    # -- requests --------------------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[dict] = None,
        files: Optional[dict] = None,
        data: Optional[dict] = None,
        params: Optional[dict] = None,
        expect_json: bool = True,
        billed: bool = False,
    ) -> Any:
        """
        Perform one API call, retrying retryable failures (R9.9).

        Args:
            method:      "GET" / "POST" / …
            path:        Path appended to `base_url`, or a full URL.
            json_body:   JSON payload.
            files/data:  multipart payload (`requests` semantics).
            params:      Query string.
            expect_json: Parse the response as JSON; otherwise return `bytes`.
            billed:      The request starts a paid task. Only a 429 is retried: after
                         a timeout, a dropped connection or a 5xx the task may
                         already be running, and a retry would buy it again.
                         Redirects are not followed: a 307 or 308 repeats the POST.

        Returns:
            Parsed JSON (dict / list) or raw `bytes`.

        Raises:
            CloudAPIError subclass — terminal errors immediately, retryable ones
            after `max_retries` attempts.
        """
        requests = _requests()
        url = path if path.startswith("http") else f"{self.base_url}/{path.lstrip('/')}"
        label = "cloud endpoint" if self.redact_errors else url
        allow_redirects = self.allow_redirects and not billed
        request_options = {} if allow_redirects else {"allow_redirects": False}

        last: Optional[CloudAPIError] = None
        for attempt in range(self.max_retries + 1):
            timeout = self.timeout
            if self.deadline is not None:
                timeout = min(timeout, remaining_time(self.deadline))
            retry_after = None
            try:
                resp = self.session.request(
                    method, url, json=json_body, files=files, data=data,
                    params=params, timeout=timeout, **request_options,
                )
            except (requests.ConnectionError, requests.Timeout) as e:
                detail = type(e).__name__ if self.redact_errors else str(e)
                last = CloudAPIServerError(f"{method} {label} failed at transport level: {detail}")
            except requests.exceptions.RequestException as e:
                if not self.redact_errors:
                    raise
                raise CloudAPIError(f"{method} {label} failed: {type(e).__name__}") from None
            else:
                if resp.ok and (allow_redirects or resp.status_code < 300):
                    if not expect_json:
                        return resp.content
                    try:
                        return resp.json()
                    except ValueError as e:
                        if self.redact_errors:
                            raise CloudAPIError(
                                f"{method} {label} returned a non-JSON response",
                                status=resp.status_code,
                            ) from None
                        raise CloudAPIError(
                            f"{method} {url} returned {resp.status_code} with a "
                            f"non-JSON body: {_truncate(resp.text)}"
                        ) from e
                if billed and 300 <= resp.status_code < 400:
                    raise CloudAPIError(
                        f"{method} {label} was redirected (HTTP {resp.status_code}). A paid "
                        "request is not sent again: check the base URL.", status=resp.status_code)
                try:
                    body: Any = resp.json()
                except ValueError:
                    body = resp.text
                err = self.error_classifier(resp.status_code, body)
                if self.redact_errors:
                    err = type(err)(f"{method} {label} returned HTTP {resp.status_code}",
                                    status=resp.status_code)
                if not err.retryable:
                    raise err
                last = err
                if not billed or err.status == 429:
                    retry_after = resp.headers.get("Retry-After")
                if retry_after and self.deadline is None:
                    try:
                        time.sleep(min(float(retry_after), 60.0))
                    except ValueError:
                        pass

            if billed and last.status != 429:
                raise type(last)(
                    f"{last}. The task may have been accepted and billed: check it "
                    "with the provider before submitting again.",
                    status=last.status, payload=last.payload)

            if attempt < self.max_retries:
                delay = self.backoff * (2 ** attempt)
                if self.deadline is not None and retry_after and retry_after.strip().isdecimal():
                    delay = max(delay, float(retry_after))
                if self.deadline is not None and delay >= remaining_time(self.deadline):
                    raise CloudTaskTimeout("Retry would exceed the cloud task deadline")
                logger.warning("[cloud_api] %s %s attempt %d/%d failed (%s); retrying in %.1fs",
                               method, label, attempt + 1, self.max_retries + 1, last, delay)
                time.sleep(delay)

        assert last is not None
        raise last

    def download(self, url: str, *, max_bytes: Optional[int] = None) -> bytes:
        """
        Fetch a generated artifact. Signed asset URLs are short-lived — call this
        immediately after the task reports success.

        Args:
            url: Absolute URL from the task output.
            max_bytes: Reject anything larger, so a wrong URL cannot fill a disk.

        Returns:
            The file content.
        """
        content = self.request("GET", url, expect_json=False)
        source = "" if self.redact_errors else f": {url}"
        if max_bytes is not None and len(content) > max_bytes:
            raise CloudAPIError(
                f"downloaded artifact is {len(content)} bytes, over the "
                f"{max_bytes} byte limit{source}")
        if not content:
            raise CloudAPIError(f"downloaded artifact is empty{source}")
        return content


# ── Polling ───────────────────────────────────────────────────────────────────


def poll_task(
    fetch: Callable[[], dict],
    *,
    task_id: str,
    timeout: float = 300.0,
    poll_interval: float = 3.0,
    done_states: Iterable[str],
    failed_states: Iterable[str],
    state_key: str = "status",
    progress_key: str = "progress",
    verbose: bool = False,
    deadline: Optional[float] = None,
) -> dict:
    """
    Block until a provider task reaches a terminal state (R9.6).

    Args:
        fetch:         Callable returning the decoded task object.
        task_id:       Only used for messages — every error carries it.
        timeout:       Wall-clock budget in seconds.
        deadline:      Optional absolute monotonic deadline shared with the client.
        poll_interval: Seconds between polls.
        done_states:   States meaning success (compared case-insensitively).
        failed_states: States meaning failure.
        state_key:     Field holding the state.
        progress_key:  Field holding 0-100 progress, when the provider sends one.
        verbose:       Print progress; otherwise only DEBUG logs (R3.7).

    Returns:
        The task object in its successful terminal state.

    Raises:
        CloudTaskFailed:  provider reported failure.
        CloudTaskTimeout: budget exhausted; the task may still finish server-side,
                          the error carries `task_id` so it can be fetched later.
    """
    done = {s.lower() for s in done_states}
    failed = {s.lower() for s in failed_states}
    if deadline is None:
        deadline = time.monotonic() + timeout
    last_progress = -1

    while True:
        task = fetch()
        state = str(task.get(state_key, "")).lower()
        progress = task.get(progress_key)

        if progress != last_progress:
            last_progress = progress
            logger.debug("[cloud_api] task %s: %s (%s%%)", task_id, state, progress)
            if verbose:
                print(f"[cloud_api] task {task_id}: {state} ({progress}%)")

        if state in done:
            return task
        if state in failed:
            raise CloudTaskFailed(
                f"task {task_id} ended as {state!r}: {_truncate(task)}",
                task_id=task_id, payload=task)

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CloudTaskTimeout(
                f"task {task_id} still {state!r} after {timeout:.0f}s. It may still "
                f"finish server-side — query it with the task id above, or raise "
                f"`timeout=` on the model.",
                task_id=task_id, payload=task)
        if poll_interval > 0:
            time.sleep(min(poll_interval, remaining))


# ── Response cache ────────────────────────────────────────────────────────────


def request_hash(payload: dict) -> str:
    """
    Stable sha256 over a request description (R9.8).

    The payload must contain everything that changes the output — model version,
    prompt, image bytes hash, every generation parameter, the output format.
    Never put the API key in it.
    """
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def bytes_hash(data: bytes) -> str:
    """sha256 of a binary input, e.g. the reference image."""
    return hashlib.sha256(data).hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    """Publish a complete file; a crash must not expose a partial cache hit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class ResponseCache:
    """
    Content-addressed cache of generated artifacts.

    A cloud call costs credits, so an identical request must never be sent twice
    (R9.8). Layout::

        <cache_dir>/<provider>/<hash>.<ext>        the artifact
        <cache_dir>/<provider>/<hash>.meta.json    request description + task id

    Args:
        cache_dir: Root directory. `None` disables caching entirely.
        provider:  Sub-directory name, so two providers never collide.
    """

    def __init__(self, cache_dir: Optional[str | Path], provider: str):
        self.root = Path(cache_dir).expanduser() / provider if cache_dir else None
        self.provider = provider

    @property
    def enabled(self) -> bool:
        return self.root is not None

    def _paths(self, key: str, ext: str) -> tuple[Path, Path]:
        assert self.root is not None
        return self.root / f"{key}.{ext}", self.root / f"{key}.meta.json"

    def get(self, key: str, ext: str = "glb") -> Optional[bytes]:
        """Cached artifact bytes, or None. Performs no network I/O, ever."""
        if not self.enabled:
            return None
        blob, _ = self._paths(key, ext)
        if blob.is_file() and blob.stat().st_size > 0:
            logger.info("[cloud_api] cache hit (%s): %s", self.provider, blob.name)
            return blob.read_bytes()
        return None

    def put(self, key: str, data: bytes, meta: dict, ext: str = "glb") -> Path:
        """Store an artifact plus the request that produced it. Returns its path."""
        if not self.enabled:
            return Path()
        blob, meta_path = self._paths(key, ext)
        # Publish the blob last: its presence is what ``get`` treats as success.
        _atomic_write(meta_path,
            json.dumps({**meta, "cache_key": key, "bytes": len(data)},
                       indent=2, ensure_ascii=False, default=str).encode("utf-8"),
        )
        _atomic_write(blob, data)
        return blob


# ── Input encoding ────────────────────────────────────────────────────────────


def image_to_png_bytes(image: Any) -> bytes:
    """
    Normalize an image input to PNG bytes.

    Accepts a `PIL.Image.Image`, raw `bytes` (returned unchanged), or a
    `np.ndarray`. Paths are rejected on purpose — `model_require.md` R3.2 says a
    model takes the object, not a path.

    Returns:
        PNG-encoded bytes (RGBA preserved when present).
    """
    if isinstance(image, (bytes, bytearray)):
        return bytes(image)
    if isinstance(image, (str, Path)):
        raise TypeError(
            "models take an image object, not a path (model_require.md R3.2). "
            "Open it in the operator: Image.open(path).convert('RGBA')"
        )

    from io import BytesIO  # noqa: PLC0415

    from PIL import Image as PILImage  # noqa: PLC0415

    if not isinstance(image, PILImage.Image):
        try:
            import numpy as np  # noqa: PLC0415
        except ImportError:
            np = None  # type: ignore[assignment]
        if np is not None and isinstance(image, np.ndarray):
            image = PILImage.fromarray(image)
        else:
            raise TypeError(
                f"unsupported image type {type(image).__name__}; expected "
                f"PIL.Image.Image, numpy.ndarray or bytes"
            )

    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def image_to_data_uri(image: Any, mime: str = "image/png") -> str:
    """PNG data URI (`data:image/png;base64,…`) for providers that take one inline."""
    import base64  # noqa: PLC0415

    payload = base64.b64encode(image_to_png_bytes(image)).decode("ascii")
    return f"data:{mime};base64,{payload}"
