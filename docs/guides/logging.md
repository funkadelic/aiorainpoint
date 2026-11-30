# Logging and privacy

Every module logs under the `aiorainpoint` logger. To see the debug lines:

```python
import logging

logging.basicConfig()  # or any handler your application already installs
logging.getLogger("aiorainpoint").setLevel(logging.DEBUG)
```

The debug output is written to be pasted into a public issue. Lines carry keys, integer counts, response codes, and the hardware model and model code. They never carry the account email, a home or device name, a MAC, `deviceName`, `productKey`, `iotId`, or any other text from the cloud.

The exception is a push frame the client does not recognize. At DEBUG, it is logged verbatim, up to 1024 characters, so its format can be worked out. These frames can carry account and hub ids, so check those lines before posting them. So are tracebacks from your own token listeners, which the client logs as-is when a callback raises.

Where a line needs to say more about a cloud record, it logs the record's shape through `summarize_record`: its type, its size and its field names, never the values. A field the cloud starts sending later appears by name only.

The one line that mentions credentials is the MQTT connect line. It logs only the username's length and the client id's length plus its last four characters, which come from a timestamp.

The hardware model appears in some lines on purpose: it names a product line rather than a unit, and it is what a new-device report needs.
