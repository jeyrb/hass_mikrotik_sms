"""The Mikrotik SMS notification integration"""

DOMAIN = "mikrotik_sms"

DEFAULT_USERNAME = "hass"
DEFAULT_MODEM_PORT = "lte1"
DEFAULT_TIMEOUT = 20
CONF_MODEM_PORT = "port"  # the router's LTE interface, e.g. lte1, not a TCP port
CONF_API_PORT = "api_port"
CONF_SMSC = "smscentre"
CONF_TIMEOUT = "timeout"
CONF_COUNTRY_CODES_ALLOWED = "country_codes_allowed"
CONF_BAN_PREMIUM = "ban_premium"
