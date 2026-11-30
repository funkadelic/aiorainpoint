# Errors

| Exception | Raised when |
| --- | --- |
| `RainPointError` | Base class for every error the client raises itself. |
| `RainPointApiError` | A call failed at the API level: a non-200 status, a non-zero response code (other than code 4 on a control call), or a login the cloud refused. |
| `RainPointDecodeError` | A decoder could not read a payload. Also a `ValueError`, so existing `except ValueError` handlers catch it. `decode_generic` never raises it, and returns a dict with an `error` key instead. See [Supported models](models.md#decoding-a-reading). |
| `RainPointThrottledError` | The login endpoint is throttling the client. Subclasses `RainPointApiError`, and carries `retry_after` in seconds. See [Authentication and sessions](auth.md#login-throttling). |

Network failures are not wrapped: they come through as aiohttp's own exceptions, such as `aiohttp.ClientError`.

Catch `RainPointThrottledError` before `RainPointApiError` to tell "wait and retry" apart from "the credentials or the request are wrong".

A session rejection (code 1001 or 1004) raises `RainPointApiError` for that call, and the next call logs in again, so a caller that retries on its next poll recovers without doing anything else. A rejection of a token another request has already replaced changes nothing, and during the [repeated-rejection backoff](auth.md#repeated-rejections) the client keeps its token; see [When the cloud rejects the session](auth.md#when-the-cloud-rejects-the-session).

The control methods return `None` rather than raising when the cloud accepts a command but sends no state back. A code 4 answer, meaning the device was already in the state the command asked for, also returns normally.

The push client never raises to its caller. It logs connection failures and keeps retrying; read `connected` or register a state listener to follow it.
