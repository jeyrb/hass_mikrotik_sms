[![Rhizomatics Open Source](https://avatars.githubusercontent.com/u/162821163?s=96&v=4)](https://github.com/rhizomatics)

# Mikrotik SMS Notifier

Notify implementation using the SMS service provided by an LTE modem on Mikrotik routers.

## Features

- Send SMS notifications via Mikrotik LTE modem
- Supports multiple recipients
- Filters invalid, premium-rate, and international numbers
- Encrypted connection to the router (`api-ssl`)
- Customizable country code restrictions
- Easy integration with Home Assistant via Marketplace (previously *HACS*)
- Optionally use E.164 international style phone numbers
- Standard Home Assistant notify usage

## Setup

### Prerequisites

- Home Assistant installed and running
- Mikrotik router with LTE modem and SMS capability
- Home Assistant Marketplace enabled in *Settings*

### Installation

1. Register this GitHub repo as a custom repo
in your [Home Assistant Marketplace](https://www.home-assistant.io/integrations/marketplace/) configuration.
2. Install the integration via Home Assistant Marketplace.

### Configuration

A username and password is required on the Mikrotik router.

Configure in the main Home Assistant config yaml, or an included notify.yaml

```yaml
- name: Mikrotik SMS
  platform: mikrotik_sms
  host: 192.168.88.1 # LAN IP address or name of your Mikrotik router
  username: !secret mikrotik_user
  password: !secret mikrotik_password
  ssl: true # recommended, see Security below
  port: lte1 # the router's LTE interface
  ban_premium: true # default
  country_codes_allowed: # Home Assistant's own country is always added
    - 91
    - 43
```

Add the user and password credentials to the HomeAssistant `secrets.yaml` file

```yaml
mikrotik_user: your_username
mikrotik_password: your_password
```

## Options

- `host` is required: there is no default router address
- `port` is the router's LTE interface, `lte1` by default
- `ssl` connects to the router's encrypted `api-ssl` service instead of the plain `api` service. Defaults to `false` for existing setups, which logs a warning at startup
- `verify_ssl` checks the router's certificate, `true` by default: see Security below
- `api_port` overrides the router API's TCP port, by default 8728, or 8729 with `ssl`
- An `smscentre` can be configured if needed by mobile provider
- `timeout` can be changed from the default 20 seconds to another value in seconds. It applies to each step of talking to the router: connecting, logging in and each command
- `ban_premium` can be set to `false` to allow sending to premium-rate and shared-cost numbers
- `country_codes_allowed` is a list of country codes to allow sending to those countries (a comma-separated string like `91, 43` also works). The country code of the country configured in Home Assistant is always allowed.
  - To allow calling to any international code, use `0` as the wildcard country code.
  - If Home Assistant has no country set, only the listed codes are allowed, and numbers must be written in international `+` form

## Security

RouterOS only accepts the password in plain text, so without `ssl: true` anyone who can see traffic between Home Assistant and the router can read it. To use `ssl`:

1. Give the router a certificate and enable `api-ssl` with it, for example
   `/certificate add name=api common-name=192.168.88.1`, then `/certificate sign api`, then
   `/ip service set api-ssl certificate=api disabled=no`
2. Set `ssl: true`. A certificate the router signed itself won't pass `verify_ssl`, as Home Assistant doesn't trust it:
   either set `verify_ssl: false`, which still encrypts the connection but doesn't prove it reached your router,
   or use a certificate from a CA that Home Assistant trusts, whose name matches `host`.
3. Once Home Assistant connects, disable the plain service with `/ip service disable api`

Also on the router:

- Give Home Assistant its own user rather than `admin`, in a group without policies it doesn't need, such as `ftp`, `ssh`, `winbox`, `web`, `policy`, `password`, `sensitive` and `reboot`
- Restrict the API service to Home Assistant's address, for example `/ip service set api-ssl address=<Home Assistant IP>/32`

## Usage

There is no separate `action` for this, it implements a notify platform. All you need is a message and one or more target phone numbers.

- Every target is checked before anything is sent: if any number is invalid or not allowed, the action fails and no SMS is sent
- A message too long for one SMS is truncated: 160 characters of the standard SMS alphabet, or 70 if it uses any other character, such as an emoji
- In the `data` section, `type` (`class-0`, `class-1` or `ussd`) and `channel` (a number) can optionally be specified. See the Mikrotik documentation for what those do.

### Example Action

```yaml
- action: notify.mikrotik_sms
  data:
    message: Front doorbell pressed
    target:
      - '+447400123456'
```

For more sophisticated usage, see the [SMS](https://supernotify.rhizomatics.org.uk/transports/sms/) support available in [Supernotify](https://supernotify.rhizomatics.org.uk/) on official Marketplace. This will allow SMS to be sent alongside other means, like mobile push, email or voice notifications, and also supports associating phone numbers with people.

## Reference

[Mikrotik SMS Documentation](https://wiki.mikrotik.com/wiki/Manual:Tools/Sms)

## Licence

Apache 2.0 Licence
