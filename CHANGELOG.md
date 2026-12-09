## 0.11.0
- **Breaking**: `host` must now be set; it used to default to `192.168.88.200`
- New `ssl`, `verify_ssl` and `api_port` options to connect to the router's encrypted `api-ssl` service.
  Without `ssl`, the router password crosses the network unencrypted, and a warning is logged at startup
- Router calls no longer block Home Assistant's event loop, and `timeout` now applies to them
- No longer needs the `async_timeout` package, which Home Assistant doesn't always install
- A router that can't be reached at startup no longer stops the notify service being created
- Every target is checked before anything is sent; a bad number, SMS type or channel fails the action with a clear message
- Router failures are reported to the caller instead of being logged and ignored
- Startup connection check now logs out of the router
- `ban_premium` also blocks shared-cost numbers
- An unrecognised Home Assistant country no longer allows every country
- Long messages are truncated to fit one SMS in the encoding they need: 160 GSM characters, or 70 otherwise
- `country_codes_allowed` accepts a comma-separated string as well as a list
- Removed the `mikrotik_sms.configured` entity, which exposed router settings
- Message text and phone numbers are no longer logged; connection details only at debug
## 0.10.0
- Python 3.13 support dropped, and Home Assistant prior to 2026.4
  - These might continue to work, but no longer being tested automatically as part of release process
- Updated imports from recent HA changes
- Dependency refresh
## 0.9.4
- Update build system to uv and refresh dependencies
