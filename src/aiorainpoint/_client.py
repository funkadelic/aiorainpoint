"""
RainPoint API client.

This module contains the main RainPointClient class for communicating
with the RainPoint cloud API.
"""

import asyncio
import hashlib
import logging
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp

from ._utils import _RecordSummary

_LOGGER = logging.getLogger(__name__)

# When the cloud throttles the login endpoint -- an HTTP 403 block or a
# code 9993 "operate too frequently" body -- stop issuing further login
# requests for this long. Every caller (coordinator poll, MQTT credential
# supervisor, config flow) funnels through ensure_logged_in, so this cap
# keeps their combined retry pressure from turning a soft throttle into a
# sustained ban.
_LOGIN_COOLDOWN_SECONDS = 120

# How far back _maybe_invalidate_token looks when deciding whether the session
# rejections it is seeing are a flood rather than one-off displacements, and how
# many it takes. A genuine displacement is one rejection: something logged in
# elsewhere, this session was expired, and the next call re-authenticated. A
# code the cloud returns for some other reason on a polled endpoint produces one
# rejection per poll forever, because the transition guard below bounds
# invalidations within a token generation and every forced re-login starts a new
# one.
#
# Three rather than two, because two unrelated displacements inside an hour is
# an ordinary afternoon on an account someone also uses from the app, and a
# WARNING on that is a false alarm in a support log. Nothing is lost by waiting:
# at the default 120s poll a real flood is 30 an hour, so it reaches three
# within about four minutes, and the line repeats at each backoff step after
# that.
#
_INVALIDATION_FLOOD_WINDOW_SECONDS = 3600
_INVALIDATION_FLOOD_MIN_COUNT = 3

# Once a flood is seen, rejections stop expiring the token for this long,
# doubling up to the cap. Calls keep using the token meanwhile, so a code that
# rejects only some endpoints leaves the others (valve control included)
# working. The backoff persists until no rejection lands for a full flood
# window after it expires, so a single displacement later on re-logs in at once.
_RELOGIN_BACKOFF_BASE_SECONDS = 240
_RELOGIN_BACKOFF_MAX_SECONDS = 3600

# The RainPoint cloud edge (nginx) returns a bare HTTP 403 for Home Assistant's
# default aiohttp User-Agent ("HomeAssistant/<ver> aiohttp/<ver> Python/<ver>")
# before the request reaches the application, so every API call must send a
# different one. The block targets the HomeAssistant User-Agent specifically:
# browser, okhttp, and plain aiohttp User-Agents all pass, so any ordinary
# non-bot value works. okhttp is a common mobile HTTP stack; this is not pinned
# to a captured app version.
_USER_AGENT = "okhttp/4.9.3"

# Application codes the cloud returns when it is rejecting the session rather
# than the request. 1001 ("NOT_TOKEN") means the auth token is missing or has
# been invalidated server-side -- which can happen before its advertised local
# expiry, e.g. a login elsewhere under the same deviceId. 1004 has been
# observed carrying the same meaning when a concurrent login on the same
# account displaces this session. Neither code's meaning is treated as a
# settled fact here; recognition does not depend on knowing which numeric code
# carries which case. The set is applied unconditionally to every endpoint
# rather than gated per endpoint, and that is safe because the predicate below
# acts only on the token that is still current.
_SESSION_REJECTED_CODES = frozenset({1001, 1004})

# The datapoint code controlWorkModeDP carries for a Bluetooth-backed valve
# command. Every committed catalog variant declaring the CTL_BT_WATER control
# identity declares it at this code, so the literal the client sends is
# pinned by the catalog rather than assumed.
_DP_CODE_CTL_BT_WATER = 1


class RainPointError(Exception):
    """Base for the errors the client raises itself; aiohttp transport errors propagate unwrapped."""


class RainPointApiError(RainPointError):
    """A call failed at the API level, such as a non-200 status or a non-zero response code."""


class RainPointDecodeError(RainPointError, ValueError):
    """A decoder could not read a payload; a ValueError, so existing handlers keep catching it."""


class RainPointThrottledError(RainPointApiError):
    """Login is refused because the server is throttling us, not because the
    credentials are wrong.

    Carries ``retry_after`` (seconds) so callers can surface a "please wait"
    message or back off, instead of treating it as an authentication failure.
    Subclasses RainPointApiError so existing handlers keep working.
    """

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after


_BASE_URL = "https://region3.homgarus.com"


def _check_app_code(app_code: int) -> None:
    if type(app_code) is not int or app_code not in (1, 2):
        raise ValueError(f"app_code must be 1 (HomGar) or 2 (RainPoint), got {app_code!r}")


async def fetch_product_catalog(session: aiohttp.ClientSession, base_url: str = _BASE_URL, app_code: int = 2) -> list[dict]:
    """Fetch the app_code app's productModel catalog as a list of model entries, without logging in.

    The endpoint needs no auth token, so this never touches an account session.
    Its "data" is an object whose "models" key holds the entries; a bare list
    is passed through, and any other shape yields [].
    """
    _check_app_code(app_code)
    url = f"{base_url}/app/common/core/productModel"
    _LOGGER.debug("API call: fetch_product_catalog URL=%s", url)
    headers = {"appCode": str(app_code), "lang": "en", "User-Agent": _USER_AGENT}
    async with session.get(url, headers=headers) as resp:
        if resp.status != 200:
            raise RainPointApiError(f"fetch_product_catalog HTTP {resp.status}")
        data = await resp.json()
    if not isinstance(data, dict):
        raise RainPointApiError(f"fetch_product_catalog returned a {type(data).__name__}, not an object")
    _LOGGER.debug("API response: fetch_product_catalog code=%s", data.get("code"))
    if data.get("code") != 0:
        _LOGGER.debug("fetch_product_catalog failed response: %s", _RecordSummary(data))
        raise RainPointApiError(f"fetch_product_catalog failed: code {data.get('code')}")
    payload = data.get("data") or []
    if isinstance(payload, dict):
        payload = payload.get("models") or []
    if not isinstance(payload, list):
        _LOGGER.debug("fetch_product_catalog returned an unusable data shape: %s", type(payload).__name__)
        return []
    return payload


class RainPointClient:
    """The RainPoint cloud API client every read and write in this integration goes through.

    Holds the account credentials and the session token, refreshes the token on
    demand, and exposes one method per cloud endpoint the client uses.
    """

    def __init__(
        self,
        area_code: str,
        email: str,
        password: str,
        session: aiohttp.ClientSession,
        *,
        app_code: int = 2,
    ):
        """Bind a client to one account, over a caller-supplied aiohttp session.

        app_code selects the vendor app the account belongs to: 2 for RainPoint, 1 for HomGar.
        """
        _check_app_code(app_code)
        self._area_code = area_code
        self._email = email
        self._password = password  # cleartext, HA will store
        self._session = session
        self._app_code = str(app_code)

        _LOGGER.info("RainPointClient initialized with app_code: %s", self._app_code)

        self._token: str | None = None
        self._refresh_token: str | None = None
        self._token_expires_at: datetime | None = None

        # Serialize logins so concurrent callers (coordinator + MQTT
        # supervisor) coalesce into one request instead of firing several
        # simultaneous login POSTs while the token is invalid.
        self._login_lock = asyncio.Lock()
        # When each recent session invalidation happened, pruned to the flood
        # window. Only the log line reads it, so a client that never sees a
        # rejection carries an empty list forever.
        self._recent_invalidations: list[datetime] = []
        # During a flood, rejections leave the token alone until this time.
        self._relogin_backoff_level = 0
        self._relogin_not_before: datetime | None = None
        # Set when the server throttles the login endpoint; blocks further
        # network login attempts until it passes.
        self._login_cooldown_until: datetime | None = None

        self._base_url = _BASE_URL

        # Listeners notified when the HTTP layer rotates its token via a
        # re-login (not the initial login). Kept decoupled from any
        # particular subscriber (e.g. the MQTT client) so this module never
        # imports the mqtt layer -- the supervisor must never keep running on
        # credentials the HTTP layer has superseded.
        self._relogin_listeners: list[Callable[[], None]] = []
        # Deliberately a separate list from _relogin_listeners: an invalidation
        # is not a rotation, the token has not been replaced yet. The relogin
        # subscribers include the MQTT credential supervisor, which must keep
        # firing only on an actual rotation, not on the moment the cached
        # token is merely known to be dead.
        self._token_invalidated_listeners: list[Callable[[], None]] = []

    # --- token state helpers ---

    def register_relogin_listener(self, callback: Callable[[], None]) -> None:
        """Register a callback fired synchronously after a re-login rotates the token.

        Not fired on the initial login of a session -- only when the token is
        replaced while a previous token was already held.
        """
        self._relogin_listeners.append(callback)

    def register_token_invalidated_listener(self, callback: Callable[[], None]) -> None:
        """Register a callback fired synchronously when a rejection expires the cached token.

        Its purpose is to let the caller persist the now-known-dead expiry, so
        a later rebuild of the client (e.g. after a re-authentication) does
        not replay it. Does not fire when the rejection predicate declines to
        act.
        """
        self._token_invalidated_listeners.append(callback)

    def _auth_headers(self) -> dict:
        """Generate authentication headers for API calls."""
        if not self._token:
            raise RainPointApiError("Token not available")
        return {
            "auth": self._token,
            "lang": "en",
            "appCode": self._app_code,
            "version": "1.16.1065",
            "sceneType": "1",
            "User-Agent": _USER_AGENT,
        }

    def restore_tokens(self, data: Mapping[str, Any]) -> None:
        """Restore tokens from a dict shaped like export_tokens() output."""
        self._token = data.get("token")
        self._refresh_token = data.get("refresh_token")
        ts = data.get("token_expires_at")
        if ts is not None:
            try:
                self._token_expires_at = datetime.fromtimestamp(ts, tz=UTC)
            except (TypeError, ValueError, OSError):
                self._token_expires_at = None

    def export_tokens(self) -> dict:
        """Export token state; callers that persist the tokens store them under these keys."""
        return {
            "token": self._token,
            "refresh_token": self._refresh_token,
            "token_expires_at": int(self._token_expires_at.timestamp()) if self._token_expires_at else None,
        }

    def _token_valid(self) -> bool:
        if not self._token or not self._token_expires_at:
            return False
        # refresh a little before expiry
        return datetime.now(UTC) < (self._token_expires_at - timedelta(minutes=5))

    def _maybe_invalidate_token(self, code, request_token) -> None:
        """Force a re-login when the server rejects the session (a recognized code).

        The local expiry is only advisory: a persisted token can be invalidated
        server-side before it expires. Expire -- but keep -- the cached token so
        the next ensure_logged_in re-authenticates while _login still sees a
        prior token and treats the attempt as a relogin, firing the rotation
        listeners (token persistence, MQTT credential refresh) that a genuine
        initial login would skip.

        Only act when the rejected request carried the token that is still
        current: under concurrent requests a slow rejection for an
        already-replaced token must not invalidate the fresh one. Also only act
        when the token is still live, so this is a transition rather than a
        repeat: that makes the invalidation happen at most once per token
        generation, which is what keeps a code the cloud may overload from
        producing repeated work.
        """
        if (
            code in _SESSION_REJECTED_CODES
            and request_token is not None
            and request_token == self._token
            and self._token_expires_at is not None
            and not self._in_relogin_backoff()
        ):
            self._record_invalidation(code)
            self._token_expires_at = None
            for callback in self._token_invalidated_listeners:
                # Isolate each callback in its own try/except, mirroring the
                # relogin loop's isolation and for the same reason: this runs
                # inside every API method's error path, and a raising
                # subscriber must not replace a session error with an
                # unrelated one nor skip the subscribers after it.
                try:
                    callback()
                except Exception:
                    _LOGGER.exception("RainPoint token-invalidated listener raised; continuing")

    def _in_relogin_backoff(self) -> bool:
        return self._relogin_not_before is not None and datetime.now(UTC) < self._relogin_not_before

    def _record_invalidation(self, code) -> None:
        """Log this invalidation; once it is one of several in the window, warn and back off further ones.

        Every forced re-login used to log the same INFO line, so a session
        displaced once on Tuesday and a session re-authenticating every two
        minutes since Tuesday read identically in a support log. The count and
        the window are what separate them, and they are what a reporter can
        paste without knowing any of this.

        Reports the rate it observed, not a cause. Whether the code really
        means a displaced session is exactly what is unsettled about 1001 and
        1004, so a line asserting the rejections are bogus would be stating the
        thing nobody has confirmed. The backoff costs a genuinely displaced
        session a delayed reconnect, which is the trade for not logging in once
        per poll indefinitely.

        Counted per client rather than per token generation on purpose: the
        transition guard already holds each generation to one invalidation, so
        a count that reset with the generation could never exceed one and would
        say nothing. This is the cross-generation view that guard cannot give.

        Says nothing about which code carries which meaning, since neither
        1001 nor 1004 is settled, and reports only what was observed. Carries
        no identifier: the numeric code, a count and a window are the whole
        line.
        """
        now = datetime.now(UTC)
        window = timedelta(seconds=_INVALIDATION_FLOOD_WINDOW_SECONDS)
        cutoff = now - window
        self._recent_invalidations = [seen for seen in self._recent_invalidations if seen > cutoff]
        self._recent_invalidations.append(now)

        if self._relogin_not_before is not None and now - self._relogin_not_before >= window:
            self._relogin_backoff_level = 0
        if len(self._recent_invalidations) >= _INVALIDATION_FLOOD_MIN_COUNT or self._relogin_backoff_level:
            backoff = min(_RELOGIN_BACKOFF_BASE_SECONDS * 2**self._relogin_backoff_level, _RELOGIN_BACKOFF_MAX_SECONDS)
            self._relogin_backoff_level += 1
            self._relogin_not_before = now + timedelta(seconds=backoff)
            _LOGGER.warning(
                "RainPoint session rejected %s times in the last %s minutes (code %s); "
                "ignoring further rejections for %s minutes instead of re-logging in",
                len(self._recent_invalidations),
                _INVALIDATION_FLOOD_WINDOW_SECONDS // 60,
                code,
                backoff // 60,
            )
            return
        _LOGGER.info("RainPoint session rejected (code %s); forcing re-login on the next call", code)

    # --- login / auth ---

    def _cooldown_remaining(self) -> float:
        """Seconds left on the login cooldown, or 0 if not throttled."""
        if self._login_cooldown_until is None:
            return 0.0
        remaining = (self._login_cooldown_until - datetime.now(UTC)).total_seconds()
        return remaining if remaining > 0 else 0.0

    def _enter_login_cooldown(self, reason: str) -> None:
        """Arm the login cooldown after a server throttle signal."""
        self._login_cooldown_until = datetime.now(UTC) + timedelta(seconds=_LOGIN_COOLDOWN_SECONDS)
        _LOGGER.warning(
            "RainPoint login throttled (%s); suppressing login attempts for %ss",
            reason,
            _LOGIN_COOLDOWN_SECONDS,
        )

    def _raise_if_login_blocked(self) -> None:
        """Fast-fail, without a network call, during a server cooldown."""
        remaining = self._cooldown_remaining()
        if remaining > 0:
            raise RainPointThrottledError(f"login throttled by server; cooling down {remaining:.0f}s before retry", remaining)

    async def ensure_logged_in(self) -> None:
        """Log in unless the token is valid; raise RainPointThrottledError, with no network call, during a server cooldown."""
        if self._token_valid():
            return
        self._raise_if_login_blocked()
        async with self._login_lock:
            # Re-check under the lock: a concurrent caller may have already
            # logged in or tripped the cooldown while we waited for the lock.
            if self._token_valid():
                return
            self._raise_if_login_blocked()
            await self._login()

    async def _login(self) -> None:
        """Login with areaCode/email/password and store token info."""
        is_relogin = self._token is not None
        url = f"{self._base_url}/auth/basic/app/login"

        # Client-side MD5 hashing as per app/Postman flow
        # MD5 is mandated by the RainPoint cloud API wire protocol (not at-rest password storage).
        md5 = hashlib.md5(self._password.encode("utf-8"), usedforsecurity=False).hexdigest()

        # Device ID is required; generate deterministic 16 bytes hex
        device_id = hashlib.md5(f"{self._email}{self._area_code}".encode(), usedforsecurity=False).hexdigest()

        payload = {
            "areaCode": self._area_code,
            "phoneOrEmail": self._email,
            "password": md5,
            "deviceId": device_id,
        }

        # The account email is deliberately absent. This integration's support
        # flow asks users to paste debug logs into public GitHub issues, and an
        # email tied to a real person is worth more to an attacker, and more
        # harmful to that user, than any device identifier in the file. The
        # areaCode and appCode are what actually diagnose a failing login, and
        # the success and failure lines below say whether it worked.
        _LOGGER.debug("RainPoint login request with areaCode=%s appCode=%s", self._area_code, self._app_code)

        login_headers = {
            "Content-Type": "application/json",
            "lang": "en",
            "appCode": self._app_code,
            "User-Agent": _USER_AGENT,
        }
        async with self._session.post(url, json=payload, headers=login_headers) as resp:
            if resp.status == 403:
                # A hard edge/WAF block -- the server is refusing us outright,
                # typically after sustained request volume. Back off hard.
                self._enter_login_cooldown("HTTP 403")
                raise RainPointThrottledError(f"Login HTTP 403; cooling down {_LOGIN_COOLDOWN_SECONDS}s", _LOGIN_COOLDOWN_SECONDS)
            if resp.status != 200:
                raise RainPointApiError(f"Login HTTP {resp.status}")
            data = await resp.json()

        code = data.get("code")
        if code == 9993:
            # Soft rate limit ("operate too frequently"). Honor it before it
            # escalates into a 403.
            self._enter_login_cooldown("code 9993 operate too frequently")
            raise RainPointThrottledError(
                f"Login rate-limited (code 9993); cooling down {_LOGIN_COOLDOWN_SECONDS}s", _LOGIN_COOLDOWN_SECONDS
            )
        d = data.get("data")
        token = d.get("token") if isinstance(d, dict) else None
        if code != 0 or not isinstance(token, str) or not token:
            _LOGGER.debug("Login failed response: %s", _RecordSummary(data))
            raise RainPointApiError(f"Login failed: code {code}")

        # Worked out before any state changes, so a bad value leaves the old token in place.
        token_expired_secs = d.get("tokenExpired") or 0
        ts_server = data.get("ts")  # ms since epoch
        try:
            base = datetime.fromtimestamp(ts_server / 1000, tz=UTC) if ts_server else datetime.now(UTC)
            token_expires_at = base + timedelta(seconds=token_expired_secs)
        except (TypeError, ValueError, OverflowError, OSError) as exc:
            _LOGGER.debug("Login failed response: %s", _RecordSummary(data))
            raise RainPointApiError("Login failed: unusable token expiry") from exc

        # A clean login clears any prior throttle state.
        self._login_cooldown_until = None

        self._token = token
        self._refresh_token = d.get("refreshToken")
        self._token_expires_at = token_expires_at

        _LOGGER.info("RainPoint login successful; token expires in %s seconds", token_expired_secs)

        if is_relogin:
            # Token rotation: notify subscribers (e.g. the MQTT credential
            # supervisor) so they re-fetch rather than keep running on
            # credentials the HTTP layer just superseded. The initial login
            # of a session does not fire -- there is nothing to supersede yet.
            for callback in self._relogin_listeners:
                # Isolate each listener: a raising listener must not propagate out
                # of _login() (called from ensure_logged_in() at the top of every
                # API method) nor skip the listeners registered after it.
                try:
                    callback()
                except Exception:
                    _LOGGER.exception("RainPoint relogin listener raised; continuing")

    # --- API calls ---

    async def list_homes(self) -> list[dict]:
        """Return the account's homes as raw cloud records."""
        await self.ensure_logged_in()
        url = f"{self._base_url}/app/member/appHome/list"
        _LOGGER.debug("API call: list_homes URL=%s", url)
        request_token = self._token
        async with self._session.get(url, headers=self._auth_headers()) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"list_homes HTTP {resp.status}")
            data = await resp.json()
        _LOGGER.debug("API response: list_homes code=%s %s", data.get("code"), _RecordSummary(data.get("data")))
        if data.get("code") != 0:
            self._maybe_invalidate_token(data.get("code"), request_token)
            _LOGGER.debug("list_homes failed response: %s", _RecordSummary(data))
            raise RainPointApiError(f"list_homes failed: code {data.get('code')}")
        return data.get("data") or []

    async def get_product_catalog(self) -> list[dict]:
        """Fetch the product catalog over this client's session; see fetch_product_catalog."""
        return await fetch_product_catalog(self._session, self._base_url, int(self._app_code))

    async def get_devices_by_hid(self, hid: int) -> list[dict]:
        """Return one home's hub records, each carrying its ``subDevices``; ``hid`` is the id list_homes reports."""
        await self.ensure_logged_in()
        url = f"{self._base_url}/app/device/getDeviceByHid"
        params = {"hid": hid}
        _LOGGER.debug("API call: get_devices_by_hid URL=%s params=%s", url, params)
        request_token = self._token
        async with self._session.get(url, headers=self._auth_headers(), params=params) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"getDeviceByHid HTTP {resp.status}")
            data = await resp.json()
        _LOGGER.debug("API response: get_devices_by_hid code=%s %s", data.get("code"), _RecordSummary(data.get("data")))
        if data.get("code") != 0:
            self._maybe_invalidate_token(data.get("code"), request_token)
            _LOGGER.debug("getDeviceByHid failed response: %s", _RecordSummary(data))
            raise RainPointApiError(f"getDeviceByHid failed: code {data.get('code')}")
        return data.get("data") or []

    async def get_hub_firmware_info(self, mid: int) -> dict:
        """Return one hub's firmware check result: {"info": ..., "softVer": ...}.

        "softVer" is the installed version and is the same string the device
        record carries, so a caller that wants both versions needs this call
        alone and no cross-reference against the poll snapshot.
        """
        return await self._get_firmware_info(
            "get_hub_firmware_info", f"{self._base_url}/app/device/firmware/upgrade/info/v2", {"mid": mid}
        )

    async def get_sub_firmware_info(self, sid: int) -> dict:
        """Return one sub-device's firmware check result, same shape as the hub's.

        A different endpoint and a different addressing scheme -- `sid`, the
        same one update_sub_param writes against, not the `addr` the control
        paths use -- but the envelope is byte for byte what the hub check
        returns, confirmed against an HTV245FRF, an HCS026FRF and an HTV210B on
        2026-08-25. That is what lets both share the decode below and the one
        base class above them.

        Answered for all three of those models even though the RainPoint app
        offers a "check for updates" link on the HTV210B alone, so this is not
        gated on a model list.
        """
        return await self._get_firmware_info(
            "get_sub_firmware_info", f"{self._base_url}/app/device/sub/firmware/upgrade/info", {"sid": sid}
        )

    async def _get_firmware_info(self, label: str, url: str, params: dict) -> dict:
        """Run one firmware check and return its payload dict.

        The envelope is identical whether or not an upgrade exists, code 0 in
        both cases, so "info" being null is the only signal that the device is
        current. Callers branch on that rather than on a status code.

        The params carry an addressing identifier and stay out of the log line.
        """
        await self.ensure_logged_in()
        _LOGGER.debug("API call: %s URL=%s", label, url)
        request_token = self._token
        async with self._session.get(url, headers=self._auth_headers(), params=params) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"{label} HTTP {resp.status}")
            data = await resp.json()
        # A non-object body would make every .get below raise AttributeError, and
        # this method's caller treats an escaping exception as fatal to the consumer
        # rather than to one poll, so it is turned into the error type that caller
        # already handles.
        if not isinstance(data, dict):
            raise RainPointApiError(f"{label} returned {type(data).__name__}, not an object")
        _LOGGER.debug("API response: %s code=%s", label, data.get("code"))
        if data.get("code") != 0:
            self._maybe_invalidate_token(data.get("code"), request_token)
            _LOGGER.debug("%s failed response: %s", label, _RecordSummary(data))
            raise RainPointApiError(f"{label} failed: code {data.get('code')}")
        payload = data.get("data") or {}
        if not isinstance(payload, dict):
            _LOGGER.debug("%s returned an unusable data shape: %s", label, type(payload).__name__)
            return {}
        return payload

    async def get_multiple_device_status(self, devices: list[dict]) -> list[dict]:
        """Get status for multiple devices in one API call (more efficient)."""
        await self.ensure_logged_in()
        url = f"{self._base_url}/app/device/multipleDeviceStatus"

        # The endpoint takes only the addressing triple, not a whole device record.
        device_list = []
        for device in devices:
            device_list.append(
                {"deviceName": device.get("deviceName", ""), "mid": device["mid"], "productKey": device.get("productKey", "")}
            )

        payload = {"devices": device_list}
        _LOGGER.debug("API call: get_multiple_device_status URL=%s devices=%d", url, len(device_list))
        request_token = self._token
        async with self._session.post(url, json=payload, headers=self._auth_headers()) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"multipleDeviceStatus HTTP {resp.status}")
            data = await resp.json()
        _LOGGER.debug("API response: get_multiple_device_status code=%s %s", data.get("code"), _RecordSummary(data.get("data")))
        if data.get("code") != 0:
            self._maybe_invalidate_token(data.get("code"), request_token)
            _LOGGER.debug("multipleDeviceStatus failed response: %s", _RecordSummary(data))
            raise RainPointApiError(f"multipleDeviceStatus failed: code {data.get('code')}")

        # Convert response format to match individual device status format
        # Response has: [{"propVer": X, "status": [...], "mid": Y, "iotId": Z}, ...]
        # We need: [{"mid": Y, "subDeviceStatus": [...]}]
        converted_data = []
        for device_data in data.get("data", []):
            converted_data.append({"mid": device_data["mid"], "subDeviceStatus": device_data.get("status", [])})

        return converted_data

    async def get_device_status(self, mid: int) -> dict:
        """Get status for a single device by MID."""
        await self.ensure_logged_in()
        url = f"{self._base_url}/app/device/getDeviceStatus"
        params = {"mid": mid}
        _LOGGER.debug("API call: get_device_status URL=%s params=%s", url, params)
        request_token = self._token
        async with self._session.get(url, headers=self._auth_headers(), params=params) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"getDeviceStatus HTTP {resp.status}")
            data = await resp.json()
        _LOGGER.debug("API response: get_device_status code=%s %s", data.get("code"), _RecordSummary(data.get("data")))
        if data.get("code") != 0:
            self._maybe_invalidate_token(data.get("code"), request_token)
            _LOGGER.debug("getDeviceStatus failed response: %s", _RecordSummary(data))
            raise RainPointApiError(f"getDeviceStatus failed: code {data.get('code')}")
        return data.get("data", {})

    async def get_subscribe_status(self, device_name: str, product_key: str, mid: int, hid) -> dict:
        """Fetch fresh per-session MQTT observer credentials from subscribeStatus.

        The call also keeps the hub's polled status updating, reportedly for
        16 to 32 minutes (one hub, issue #81), so a caller polling without
        push should repeat it for each hub about every 8 minutes.

        device_name/product_key/mid identify the hub (sourced from the hub
        record, not a second login call); hid is the home the hub belongs to.
        The server requires the full subscribe envelope -- hid, hidList, a
        subscribe device list (which must carry the mid), and userInfo -- and
        rejects a bare {deviceName, productKey} with code 9999 "must not be
        null". The response carries deviceSecret; it must never be logged in the
        clear.
        """
        await self.ensure_logged_in()
        url = f"{self._base_url}/app/device/subscribeStatus"
        hid_str = str(hid)
        payload = {
            "hid": hid_str,
            "hidList": [hid_str],
            "subscribe": [{"deviceName": device_name, "mid": mid, "productKey": product_key}],
            "unsubscribe": [],
            "userInfo": {
                "deviceName": device_name,
                "deviceType": 1,
                "notice": 0,
                "productKey": product_key,
                "pushId": uuid.uuid4().hex,
            },
        }
        _LOGGER.debug("API call: get_subscribe_status URL=%s mid=%s hid=%s", url, mid, hid_str)
        request_token = self._token
        async with self._session.post(url, json=payload, headers=self._auth_headers()) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"subscribeStatus HTTP {resp.status}")
            data = await resp.json()

        if data.get("code") != 0:
            self._maybe_invalidate_token(data.get("code"), request_token)
            _LOGGER.debug("subscribeStatus failed response: code=%s", data.get("code"))
            raise RainPointApiError(f"subscribeStatus failed: code {data.get('code')}")
        resp_data = data.get("data")
        if resp_data is None:
            resp_data = {}
        if not isinstance(resp_data, dict):
            raise RainPointApiError(f"subscribeStatus returned {type(resp_data).__name__} data, not an object")
        # The response carries deviceSecret, so log only the key set -- never the
        # secret itself, not even redacted.
        _LOGGER.debug("API response: get_subscribe_status keys=%s", sorted(resp_data.keys()))
        return resp_data

    async def update_main_param(self, mid: int, param: str) -> bool:
        """Write a hub's top-level `param` blob back to the cloud.

        `param` is the same pipe-delimited string the poll reads off the hub
        record, spliced by the caller so only the field it understands
        changes. Code 0 is the only success verdict; there is no code-4
        idempotent branch here as there is on `control_work_mode` -- code 4 is
        that endpoint's already-in-state signal, never observed on this one,
        and inventing the branch would ship an untested success path.
        """
        await self.ensure_logged_in()
        url = f"{self._base_url}/app/device/main/update"
        payload = {"mid": mid, "param": param}
        request_token = self._token
        async with self._session.post(url, headers=self._auth_headers(), json=payload) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"main/update HTTP {resp.status}")
            data = await resp.json()

        code = data.get("code")
        # `param` is a cloud-supplied string being echoed back to the cloud,
        # exactly the free text the house logging rule keeps out of log
        # lines; only the integer mid and code are logged, matching
        # control_work_mode_dp's redaction rather than control_work_mode's
        # payload dump.
        _LOGGER.debug("API call: update_main_param mid=%s code=%s", mid, code)
        if code != 0:
            self._maybe_invalidate_token(code, request_token)
            raise RainPointApiError(f"main/update failed: code {code}")
        return True

    async def update_sub_param(self, mid, sid, param: str) -> bool:
        """Write a sub-device's `param` blob back to the cloud, addressed by `sid`.

        `param` is the comma-separated key=value string the poll reads off the
        sub-device record, spliced by the caller (never rebuilt here) so only
        the key it understands changes, mirroring `update_main_param`'s
        contract for the sibling hub blob. `mid` and `sid` reach the request
        body unchanged, without coercion: the capture that confirmed this
        endpoint showed the app sending `mid` as a string and `sid` as an int,
        while the sibling `main/update` endpoint accepts the integer `mid`
        this integration already sends elsewhere -- inventing a conversion
        either way would be an untested assumption. Code 0 is the only
        success verdict; there is no code-4 idempotent branch, matching
        `update_main_param` -- code 4 has never been observed on this
        endpoint either, and inventing the branch would ship an untested
        success path.
        """
        await self.ensure_logged_in()
        url = f"{self._base_url}/app/device/sub/update"
        payload = {"mid": mid, "sid": sid, "param": param}
        request_token = self._token
        async with self._session.post(url, headers=self._auth_headers(), json=payload) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"sub/update HTTP {resp.status}")
            data = await resp.json()

        code = data.get("code")
        # `param` is a cloud-supplied string being echoed back to the cloud,
        # exactly the free text the house logging rule keeps out of log
        # lines; only the mid, sid and code are logged, matching
        # update_main_param's and control_work_mode_dp's redaction.
        _LOGGER.debug("API call: update_sub_param mid=%s sid=%s code=%s", mid, sid, code)
        if code != 0:
            self._maybe_invalidate_token(code, request_token)
            raise RainPointApiError(f"sub/update failed: code {code}")
        return True

    async def control_work_mode(
        self,
        mid: int,
        addr: int,
        device_name: str,
        product_key: str,
        port: int,
        mode: int,
        duration: int | None = None,
    ) -> str | None:
        """Open or close a valve zone on a hub sub-device, or address the hub itself.

        Args:
            mid: Hub device ID.
            addr: Sub-device address (e.g. 1 for the first RF valve, 0 for the hub itself).
            device_name: Hub deviceName (MAC-based identifier).
            product_key: Hub productKey.
            port: Zone/port number (1-based).
            mode: 1 = open, 0 = close.
            duration: Run time for the call, in whatever unit the addressed device
                family reads it: seconds for the RF valves, minutes for the HIC801W
                irrigation controller, which answered a request for 2 with a run it
                reported as 120 seconds. This method sends the int as-is and converts
                nothing, so choosing the unit belongs to the caller that knows the
                family. Pass 0 on a close, since the device ignores this field on
                close commands but it must still be present in the request. Pass None
                (the default) to omit the "duration" key from the payload entirely,
                which is what a hub-addressed call (addr=0) needs: the app sends no
                duration field there, and there is no evidence an omission and an
                explicit 0 are equivalent at that address.

        Returns:
            The value of ``data["data"]`` if it is a string, or
            ``data["data"]["state"]`` if ``data["data"]`` is a dict. Returns None
            if neither condition produces a value (including when the dict response
            omits the "state" key). Callers should treat None as "no optimistic
            update available" rather than an error. Also returns normally
            (without raising) when the API returns code 4 (the addressed
            device is already in the state asked for, or still changing to it); callers cannot distinguish this from a
            code-0 success based on the return value alone.
        """
        await self.ensure_logged_in()
        url = f"{self._base_url}/app/device/controlWorkMode"
        payload = {
            "mid": mid,
            "addr": addr,
            "deviceName": device_name,
            "productKey": product_key,
            "port": port,
            "mode": mode,
            # The RainPoint app sends this field on every controlWorkMode call
            # (empty for an RF valve) and the server accepts its absence, so
            # this is an alignment change rather than a fix. The hub broadcast
            # one-shot needs param expressible on this same method, so it is
            # added here rather than introduced blind later.
            "param": "",
        }
        # Omitted rather than defaulted to 0: an absent duration and an
        # explicit 0 are different requests, and only the omission matches
        # what the app sends for a hub-addressed (addr=0) call.
        if duration is not None:
            payload["duration"] = duration
        _LOGGER.debug(
            "API call: control_work_mode URL=%s mid=%s addr=%s port=%s mode=%s duration=%s",
            url,
            mid,
            addr,
            port,
            mode,
            duration,
        )
        request_token = self._token
        async with self._session.post(url, headers=self._auth_headers(), json=payload) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"controlWorkMode HTTP {resp.status}")
            data = await resp.json()
        _LOGGER.debug("API response: control_work_mode code=%s %s", data.get("code"), _RecordSummary(data.get("data")))

        code = data.get("code")
        if code == 4:
            # Code 4 = device already in requested state or transitioning, not fatal
            _LOGGER.info("controlWorkMode: device already in requested state (code 4, idempotent): %s", _RecordSummary(data))
        elif code != 0:
            self._maybe_invalidate_token(code, request_token)
            _LOGGER.debug("controlWorkMode failed response: %s", _RecordSummary(data))
            raise RainPointApiError(f"controlWorkMode failed: code {code}")
        resp_data = data.get("data")
        if isinstance(resp_data, dict):
            state = resp_data.get("state")
            if state is None:
                _LOGGER.warning("controlWorkMode: 'data' dict has no 'state' key; %s", _RecordSummary(resp_data))
            return state
        if isinstance(resp_data, str):
            return resp_data
        if resp_data is not None:
            _LOGGER.warning(
                "controlWorkMode: unexpected 'data' type %s: %s",
                type(resp_data).__name__,
                _RecordSummary(resp_data),
            )
        else:
            _LOGGER.debug("controlWorkMode: API returned code=0 but no 'data' key; optimistic update skipped")
        return None

    async def control_work_mode_dp(
        self,
        mid: int,
        addr: int,
        device_name: str,
        product_key: str,
        port: int,
        mode: int,
        param: str,
        dp_code: int = _DP_CODE_CTL_BT_WATER,
    ) -> str | None:
        """Open or close a Bluetooth-backed valve zone over the datapoint control endpoint.

        Args:
            mid: Hub device ID.
            addr: Sub-device address.
            device_name: Hub deviceName (MAC-based identifier).
            product_key: Hub productKey.
            port: Zone/port number (1-based).
            mode: 1 = open, 0 = close.
            param: The pre-encoded 4-byte little-endian hex duration string this
                endpoint reads in place of a ``duration`` field. Callers build it
                with ``encode_dp_duration_param``; this method sends no
                ``duration`` key at all.
            dp_code: The datapoint this command addresses. Defaults to the
                Bluetooth valve code every current caller wants, so the valve path
                reads the same as it did before this became settable. An override
                must be a code the committed catalog declares for the device being
                addressed, never an arbitrary integer.

        Returns:
            The value of ``data["data"]`` if it is a string, or
            ``data["data"]["state"]`` if ``data["data"]`` is a dict. Returns None
            if neither condition produces a value (including when the dict
            response omits the "state" key). Callers should treat None as "no
            optimistic update available" rather than an error. Also returns
            normally (without raising) when the API returns code 4 (the addressed
            device is already in the state asked for, or still changing to it); callers cannot distinguish this
            from a code-0 success based on the return value alone.
        """
        await self.ensure_logged_in()
        url = f"{self._base_url}/app/device/controlWorkModeDP"
        payload = {
            "mid": mid,
            "productKey": product_key,
            "deviceName": device_name,
            "mode": mode,
            "addr": addr,
            "port": port,
            "param": param,
            "dpCode": dp_code,
        }
        # Deliberately does not log the payload or response dict the way
        # control_work_mode's debug lines do: this body carries deviceName
        # (the hub MAC) and productKey, both scrubbed by name in the capture
        # record. Only integers and the caller's own encoded string are
        # logged, per the house rule that a cloud-record log line never
        # carries cloud-supplied free text.
        _LOGGER.debug(
            "API call: control_work_mode_dp URL=%s mode=%s port=%s param=%s dpCode=%s",
            url,
            mode,
            port,
            param,
            dp_code,
        )
        request_token = self._token
        async with self._session.post(url, headers=self._auth_headers(), json=payload) as resp:
            if resp.status != 200:
                raise RainPointApiError(f"controlWorkModeDP HTTP {resp.status}")
            data = await resp.json()

        code = data.get("code")
        if code == 4:
            # Code 4 = device already in requested state or transitioning, not fatal
            _LOGGER.info("controlWorkModeDP: device already in requested state (code 4, idempotent): code=%s", code)
        elif code != 0:
            self._maybe_invalidate_token(code, request_token)
            _LOGGER.debug("controlWorkModeDP failed response: code=%s", code)
            raise RainPointApiError(f"controlWorkModeDP failed: code {code}")
        resp_data = data.get("data")
        if isinstance(resp_data, dict):
            state = resp_data.get("state")
            if state is None:
                _LOGGER.warning("controlWorkModeDP: 'data' dict has no 'state' key")
            return state
        if isinstance(resp_data, str):
            return resp_data
        if resp_data is not None:
            _LOGGER.warning(
                "controlWorkModeDP: unexpected 'data' type %s",
                type(resp_data).__name__,
            )
        else:
            _LOGGER.debug("controlWorkModeDP: API returned code=0 but no 'data' key; optimistic update skipped")
        return None
