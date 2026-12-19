# Security policy

## Supported versions

Only the latest release gets security fixes. To stay current, run `pip install --upgrade aiorainpoint`. If you use it through the RainPoint Cloud integration for Home Assistant, update the integration instead.

## Reporting a vulnerability

Report it privately through GitHub: <https://github.com/funkadelic/aiorainpoint/security/advisories/new>. Please don't open a public issue for a suspected vulnerability.

Include your aiorainpoint and Python versions, the steps to reproduce it, and what happened. Remove your RainPoint login, tokens and hardware addresses from any logs or captures first. For a problem in the Home Assistant integration, report it to [ha-rainpoint](https://github.com/funkadelic/ha-rainpoint/security/advisories/new).

One person maintains this library in their spare time, so there is no guaranteed response or fix time.

## Known limits

These come from RainPoint's cloud, so they don't need a report:

- **Login uses an MD5 hash of the password.** RainPoint's API requires it. The hash is sent over HTTPS, but treat it like the password itself.
- **The push connection trusts one pinned certificate authority.** RainPoint's push server uses a private Aliyun root certificate that isn't in public trust stores, so the library ships a copy and checks the server against it.
- **The RainPoint cloud and app are outside this project.** Report a problem with either one to RainPoint.

Do report a password, token or MAC address that shows up in logs or error messages, a way to get past the certificate checks, or a cloud response or push message that can crash or hang the program using the library.
