# aiorainpoint

[![Build](https://github.com/funkadelic/aiorainpoint/actions/workflows/tests.yml/badge.svg)](https://github.com/funkadelic/aiorainpoint/actions/workflows/tests.yml)
[![Tests](https://img.shields.io/endpoint?url=https%3A%2F%2Fgist.githubusercontent.com%2Ffunkadelic%2Fe814bc9b80ce48781f29b860011051d9%2Fraw%2Faiorainpoint-tests.json)](https://app.codecov.io/gh/funkadelic/aiorainpoint/tests/main)
[![Codecov](https://img.shields.io/codecov/c/github/funkadelic/aiorainpoint?logo=codecov)](https://codecov.io/gh/funkadelic/aiorainpoint)
[![PyPI](https://img.shields.io/pypi/v/aiorainpoint?logo=pypi)](https://pypi.org/project/aiorainpoint/)
[![License](https://img.shields.io/github/license/funkadelic/aiorainpoint.svg)](LICENSE)

Async Python client for the RainPoint Smart+ cloud API. It covers the REST endpoints, the MQTT push channel and the payload decoders for RainPoint valves, sensors and hubs. It is the client behind the [RainPoint Cloud](https://github.com/funkadelic/ha-rainpoint) Home Assistant integration.

The API reference is at [funkadelic.github.io/aiorainpoint](https://funkadelic.github.io/aiorainpoint/).

This project is not affiliated with or endorsed by RainPoint.

## Install

```sh
pip install aiorainpoint
```

Requires Python 3.13 or later.

## Usage

```python
import asyncio

import aiohttp

from aiorainpoint import RainPointClient


async def main() -> None:
    async with aiohttp.ClientSession() as session:
        # Country calling code without the plus sign, then the RainPoint app login.
        client = RainPointClient("1", "you@example.com", "your-password", session)
        for home in await client.list_homes():
            devices = await client.get_devices_by_hid(home["hid"])
            print(home["homeName"], len(devices))


asyncio.run(main())
```

The client logs in on the first call and logs in again five minutes before the token expires, or on the next call after the cloud rejects the session. Cloud errors raise `RainPointApiError`. A login refused for rate limiting raises its subclass `RainPointThrottledError`, which carries `retry_after` in seconds. Network errors come through as aiohttp's own exceptions. A model's decoder that cannot read a payload raises `RainPointDecodeError`, a `ValueError`; `decode_generic` returns an `error` key instead.

## Use a second account

The cloud keeps one session per account, so logging in here can sign out the RainPoint app on the same account. Create a second account, invite it to your home from the app, and give that one to the client.

## License

MIT
