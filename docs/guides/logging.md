# Logging and privacy

Every module logs under the `aiorainpoint` logger. To see the debug lines:

```python
import logging

logging.getLogger("aiorainpoint").setLevel(logging.DEBUG)
```

The debug output is written to be pasted into a public issue. Lines carry keys, integer counts, response codes, and the hardware model and model code. They never carry the account email, a home or device name, a MAC, `deviceName`, `productKey`, `iotId`, or any other text from the cloud.

Where a line needs to say more about a cloud record, it logs the record's shape through `summarize_record`: its type, its size and its field names, never the values. A field the cloud starts sending later appears by name only.

The one line that mentions credentials is the MQTT connect line. It logs the username's length and the client id's length plus its last four characters, enough to see that the credentials changed without exposing them.

The hardware model appears in some lines on purpose: it names a product line rather than a unit, and it is what a new-device report needs.
