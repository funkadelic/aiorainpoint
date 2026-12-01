# aiorainpoint

[![Build](https://github.com/funkadelic/aiorainpoint/actions/workflows/tests.yml/badge.svg)](https://github.com/funkadelic/aiorainpoint/actions/workflows/tests.yml)
[![Tests](https://img.shields.io/endpoint?url=https%3A%2F%2Fgist.githubusercontent.com%2Ffunkadelic%2Fe814bc9b80ce48781f29b860011051d9%2Fraw%2Faiorainpoint-tests.json)](https://app.codecov.io/gh/funkadelic/aiorainpoint/tests/main)
[![Codecov](https://img.shields.io/codecov/c/github/funkadelic/aiorainpoint?logo=codecov)](https://codecov.io/gh/funkadelic/aiorainpoint)
[![PyPI](https://img.shields.io/pypi/v/aiorainpoint?logo=pypi)](https://pypi.org/project/aiorainpoint/)
[![License](https://img.shields.io/github/license/funkadelic/aiorainpoint.svg)](LICENSE)

`aiorainpoint` is an asynchronous Python library that is a client for the RainPoint Smart+ cloud API. It manages communication with RainPoint hardware, including hubs, valves, and sensors (soil, rain, CO2, temperature/humidity). The library handles device management, state polling, push notifications via MQTT, and the decoding of proprietary device payloads. It is the client behind the [RainPoint Cloud](https://github.com/funkadelic/ha-rainpoint) Home Assistant integration.

Guides and the API reference are at [funkadelic.github.io/aiorainpoint](https://funkadelic.github.io/aiorainpoint/).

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

## License

MIT
