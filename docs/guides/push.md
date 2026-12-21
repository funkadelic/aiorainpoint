# Push channel

`RainPointMqttClient` keeps a connection to the RainPoint MQTT broker open and delivers readings as the cloud pushes them, so you do not have to wait for the next poll.

## Starting it

```python
import asyncio

from aiorainpoint import RainPointMqttClient

push = RainPointMqttClient(
    asyncio.get_running_loop(),
    client,  # a RainPointClient
    hub["deviceName"],  # any hub on the account
    hub["productKey"],
    coordinator=coordinator,
    hub_mid=hub["mid"],
    hub_hid=hid,  # the home id from list_homes
)
client.register_relogin_listener(push.on_http_relogin)
await push.async_start()
...
await push.async_disconnect()
```

The hub you pass only supplies the credentials that open the session. The session belongs to the account, so one push client carries frames for every hub on it, and each frame is routed by the hub id it names. A frame whose hub id the client cannot read is dropped with a one-time warning, so that hub gets its updates from polling only.

`async_start()` returns at once. A background task fetches credentials, connects, renews the credentials before they expire, and reconnects after a failed connect, waiting 30 seconds and doubling up to 8 minutes, each wait jittered by up to 30 percent. A connection the broker drops is not reconnected at once: it reopens at the next credential renewal or REST relogin. It never raises to the caller. `async_disconnect()` stops it.

With `on_http_relogin` registered, the push client fetches new credentials as soon as the REST client logs in again (or, if it is waiting out a failed connect, once that wait ends), instead of running on the ones that login replaced.

## Receiving readings

The coordinator is any object with these three methods. They are called on the event loop, never on the MQTT library's own thread.

| Method | Called with |
| --- | --- |
| `knows_hub_mid(mid)` | A hub id from a frame. Return `True` only for hubs you track; `last_message_at_for` records activity only for those. |
| `apply_push_update(mid, sid, raw_value, device_ts)` | One sub-device reading. `sid` is the sub-device's id on that hub (`D1` is address 1), `raw_value` its payload string for the model's decoder, and `device_ts` the device timestamp or `None`. |
| `apply_hub_push_update(mid, connected, changed_ts)` | A hub going online or offline. |

The session carries every home on the account, so frames can name hubs you never polled. Drop those in `apply_push_update` and `apply_hub_push_update`; the push client passes them through.

## Connection state

`connected` is `True` while the client holds a live connection and turns `False` on a disconnect. `last_message_at` and `last_message_at_for(mid)` give the monotonic time of the last frame overall and for one hub. `add_state_listener(callback)` runs the callback whenever any of these change.

## Polling without push

The cloud can stop updating a hub's status for hours when nothing is subscribed to that hub. In [issue #81](https://github.com/funkadelic/aiorainpoint/issues/81), one owner saw this on one hub, and a single `subscribeStatus` call kept `get_multiple_device_status` current for 16 to 32 minutes.

A running push client calls `subscribeStatus` for the hub you pass it on every connect and renewal. Whether that also covers the account's other hubs is unconfirmed. If you poll with no push client running, call `get_subscribe_status` for each hub yourself about every 8 minutes, well inside the shortest window reported:

```python
from aiorainpoint import RainPointApiError

try:
    await client.get_subscribe_status(hub["deviceName"], hub["productKey"], hub["mid"], hid)  # hid as above
except RainPointApiError:
    pass  # try again on a later poll
```

The call raises `RainPointApiError` like any other request. It returns MQTT credentials, which you can ignore and should not log, and it needs no MQTT connection.

## Transport

The connection uses TLS on port 8883 against the Aliyun IoT root CA bundled with the package. The client never subscribes to a topic: the broker delivers to the connected session unasked, and closes the connection on a subscribe.

The blocking connect runs in an executor. Pass `executor_job` to use your own, as Home Assistant does.
