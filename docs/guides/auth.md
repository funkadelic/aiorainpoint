# Authentication and sessions

## Logging in

`RainPointClient` takes the account's country calling code (without the plus sign), its email and password, and an `aiohttp.ClientSession` you own. Pass `app_code=1` for a HomGar app account; the default, `2`, is RainPoint.

There is no separate login step. Each API call (`list_homes`, `get_devices_by_hid`, the status and firmware reads, the parameter updates and the control methods) calls `ensure_logged_in()` first. That logs in when the client holds no token or the token is within five minutes of its expiry. Concurrent callers wait on one login rather than each sending their own; if it fails, each tries again in turn.

The cloud keeps one session per account, so a login here can sign out the RainPoint app on the same account.

## Use a second account

Rather than giving the client your primary RainPoint credentials, create a second account and invite it to your home. Your phone keeps the original account signed in and the client uses the member account, so both stay signed in at the same time.

1. In the RainPoint app, sign out and create a new account with a different email address (any mailbox you control works).

    Gmail and many other providers deliver `you+anything@example.com` to the same inbox as `you@example.com`. If your main login is `user@example.com`, you can sign up the second account as `user+rainpoint@example.com` and get both accounts' mail in one inbox. RainPoint treats them as separate accounts.

2. Sign back in with your original account.
3. Go to Me > Home management > your home > Members > Invite, and invite the new account's email.
4. Accept the invitation from the new account, in a separate session or on another device.
5. Sign back in to your original account on your phone and leave it there.
6. Pass the new account's email and password to `RainPointClient`.

From then on the client's logins never sign out your phone. Invited members share the same home, so the new account reaches every device and zone the original one does.

## Keeping the token across restarts

`export_tokens()` returns the token state as a dict with the keys `token`, `refresh_token` and `token_expires_at` (epoch seconds). Store it, and hand it to `restore_tokens()` on a new client before its first call to skip the login. A restored token within five minutes of its expiry is replaced by a login on that first call.

A restored token that the cloud has already revoked is rejected on first use and replaced as described below.

## When the cloud rejects the session

A call answered with code 1001 or 1004 raises `RainPointApiError`, and the client expires its token, so the next call logs in again. During the [repeated-rejection backoff](#repeated-rejections) the token is kept instead. Only a rejection of the current token counts: a slow answer to a request sent with a token that has since been replaced changes nothing.

Two listeners let you follow this:

- `register_token_invalidated_listener(callback)` fires when a rejection expires the token, for example to persist the expired state.
- `register_relogin_listener(callback)` fires after a login replaces a token the client already held. It does not fire on the first login. Wire the push client's `on_http_relogin` here, and save the new tokens.

Both run synchronously, and a callback that raises is logged and does not stop the others.

## Repeated rejections

Some accounts get a rejection on every poll rather than once. When three rejections land within an hour, the client logs a warning, expires the token as usual so the next call logs in once, and then stops acting on rejections for four minutes. A rejection after that pause starts another twice as long, up to one hour. Calls keep using the token from that login meanwhile, so endpoints the cloud still accepts, valve control included, keep working. The backoff clears once an hour passes with no rejection after it ends, so a single displacement later re-logs in at once.

## Login throttling

When the login endpoint answers with HTTP 403 or code 9993, the client raises `RainPointThrottledError` and makes no further login attempts for 120 seconds. Calls that need a login during that time raise `RainPointThrottledError` at once, without a network request. Its `retry_after` attribute holds the seconds left.
