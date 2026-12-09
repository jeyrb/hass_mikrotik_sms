"""MikroTik SMS notify platform."""

import logging
from collections.abc import Callable, Iterable
from typing import Any

import routeros_api  # type: ignore
import voluptuous as vol
from homeassistant.components.notify import PLATFORM_SCHEMA as NOTIFY_PLATFORM_SCHEMA
from homeassistant.components.notify.const import ATTR_DATA, ATTR_TARGET
from homeassistant.components.notify.legacy import BaseNotificationService
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_SSL, CONF_USERNAME, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.reload import async_setup_reload_service
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType
from phonenumbers import (
    NumberParseException,
    PhoneNumberFormat,
    PhoneNumberType,
    country_code_for_region,
    format_number,
    is_valid_number,
    number_type,
    parse,
)
from routeros_api.exceptions import RouterOsApiCommunicationError, RouterOsApiError  # type: ignore

from . import (
    CONF_API_PORT,
    CONF_BAN_PREMIUM,
    CONF_COUNTRY_CODES_ALLOWED,
    CONF_MODEM_PORT,
    CONF_SMSC,
    CONF_TIMEOUT,
    DEFAULT_MODEM_PORT,
    DEFAULT_TIMEOUT,
    DEFAULT_USERNAME,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.NOTIFY]

ATTR_CHANNEL = "channel"
ATTR_TYPE = "type"
SMS_TYPES = ("ussd", "class-0", "class-1")
BANNED_PREMIUM_TYPES = (PhoneNumberType.PREMIUM_RATE, PhoneNumberType.SHARED_COST)
# Errors from the router or the network; socket timeouts and TLS failures arrive as plain OSError
ROUTER_ERRORS = (RouterOsApiError, OSError)

# An SMS holds 160 GSM 03.38 septets, where the extension characters take two; any other
# character forces UCS-2, which holds 70 UTF-16 code units
GSM7_SEPTETS = 160
UCS2_UNITS = 70
GSM7_BASIC = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
GSM7_EXTENSION = frozenset("^{}\\[~]|€\f")

PLATFORM_SCHEMA = NOTIFY_PLATFORM_SCHEMA.extend({
    vol.Required(CONF_HOST): cv.string,
    vol.Required(CONF_USERNAME, default=DEFAULT_USERNAME): cv.string,
    vol.Required(CONF_PASSWORD): cv.string,
    vol.Optional(CONF_MODEM_PORT, default=DEFAULT_MODEM_PORT): cv.string,
    vol.Optional(CONF_API_PORT): cv.port,
    vol.Optional(CONF_SSL, default=False): cv.boolean,
    vol.Optional(CONF_VERIFY_SSL, default=True): cv.boolean,
    vol.Optional(CONF_SMSC): cv.string,
    vol.Optional(CONF_TIMEOUT, default=DEFAULT_TIMEOUT): vol.All(vol.Coerce(int), vol.Range(min=1)),
    vol.Optional(CONF_COUNTRY_CODES_ALLOWED, default=[]): vol.All(cv.ensure_list_csv, [cv.positive_int]),
    vol.Optional(CONF_BAN_PREMIUM, default=True): cv.boolean,
})


class DisallowedNumber(ServiceValidationError):
    """Valid number that configuration forbids sending to."""


class InvalidNumber(ServiceValidationError):
    """Not a usable phone number."""


def _reason(err: Exception) -> str:
    """Readable text for a router error: RouterOsApiCommunicationError's str() is a tuple repr."""
    msg = err.args[0] if err.args else err
    return msg.decode(errors="replace") if isinstance(msg, bytes) else str(msg)


def _truncate(text: str, limit: int, cost: Callable[[str], int]) -> str:
    used = 0
    for i, char in enumerate(text):
        used += cost(char)
        if used > limit:
            return text[:i]
    return text


def fit_message(message: str) -> str:
    """Truncate a message to what one SMS holds, in the encoding the message will need."""
    if all(c in GSM7_BASIC or c in GSM7_EXTENSION for c in message):
        fitted = _truncate(message, GSM7_SEPTETS, lambda c: 2 if c in GSM7_EXTENSION else 1)
    else:
        fitted = _truncate(message, UCS2_UNITS, lambda c: 2 if ord(c) > 0xFFFF else 1)
    if fitted != message:
        _LOGGER.warning("MIKROSMS Message of %s chars is too long for one SMS, truncated to %s", len(message), len(fitted))
    return fitted


class MikrotikSMSNotificationService(BaseNotificationService):
    """Implement MikroTik SMS notification service.

    The RouterOS API client blocks on its socket, so every method that talks to the router is
    synchronous: HA runs send_message in its executor, and setup calls validate_connection there.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        host: str | None = None,
        modem_port: str = DEFAULT_MODEM_PORT,
        username: str | None = None,
        password: str | None = None,
        timeout: int = DEFAULT_TIMEOUT,
        smsc: str | None = None,
        country_codes_allowed: Iterable[int] | None = None,
        ban_premium: bool = True,
        use_ssl: bool = False,
        verify_ssl: bool = True,
        api_port: int | None = None,
    ) -> None:
        """Initialize the service."""
        self.hass = hass
        self.host = host
        self.modem_port = modem_port
        self.username = username
        self.password = password
        self.smsc = str(smsc) if smsc is not None else None
        self.timeout = timeout
        self.use_ssl = use_ssl
        self.verify_ssl = verify_ssl
        self.api_port = api_port
        self.region: str | None = hass.config.country
        self.ban_premium = ban_premium
        self.country_codes_allowed: list[int] = list(country_codes_allowed) if country_codes_allowed else []
        if self.region:
            home_code = country_code_for_region(self.region)
            # phonenumbers gives 0 for a region it doesn't know, and 0 here is the allow-any wildcard
            if home_code:
                self.country_codes_allowed.append(home_code)

    def _connection_pool(self) -> routeros_api.RouterOsApiPool:
        """Make a pool that connects on first use; the caller must disconnect it."""
        pool = routeros_api.RouterOsApiPool(
            self.host,
            self.username,
            self.password,
            port=self.api_port,
            plaintext_login=True,  # the only login RouterOS 6.43+ accepts: use_ssl keeps it off the wire
            use_ssl=self.use_ssl,
            ssl_verify=self.verify_ssl,
            ssl_verify_hostname=self.verify_ssl,
        )
        pool.socket_timeout = self.timeout
        return pool

    def validate_connection(self) -> None:
        """Log in and read the SMS settings. Blocking."""
        pool = self._connection_pool()
        try:
            r = pool.get_api().get_resource("/").call("tool/sms/print")
            _LOGGER.debug("MIKROSMS Connected to %s: %s", self.host, r)
        finally:
            pool.disconnect()

    def send_message(self, message: str = "", **kwargs: Any) -> None:
        """Send an SMS to each target via the router. Blocking: HA runs it in the executor."""
        targets = kwargs.get(ATTR_TARGET)
        if not targets:
            raise ServiceValidationError("At least one target phone number is required")
        numbers = self.validated_numbers(targets)
        payload: dict[str, str] = {"port": self.modem_port, "message": fit_message(message)}
        payload.update(self._options(kwargs.get(ATTR_DATA) or {}))

        _LOGGER.debug("MIKROSMS Sending %s chars to %s target(s) via %s", len(payload["message"]), len(numbers), self.host)
        pool = self._connection_pool()
        try:
            try:
                pool.get_api()
            except ROUTER_ERRORS as e:
                raise HomeAssistantError(f"Cannot log in to MikroTik router at {self.host}: {_reason(e)}") from e
            sent = 0
            refused: list[str] = []
            for number in numbers:
                try:
                    pool.get_api().get_resource("/").call("tool/sms/send", {**payload, "phone-number": number})
                    sent += 1
                except RouterOsApiCommunicationError as e:
                    refused.append(f"{number}: {_reason(e)}")
                except ROUTER_ERRORS as e:
                    raise HomeAssistantError(
                        f"Lost MikroTik router at {self.host} after sending {sent} of {len(numbers)} SMS: {_reason(e)}"
                    ) from e
            if refused:
                raise HomeAssistantError(f"Router refused {len(refused)} of {len(numbers)} SMS: {'; '.join(refused)}")
        finally:
            pool.disconnect()

    def _options(self, data: dict[str, Any]) -> dict[str, str]:
        options: dict[str, str] = {}
        sms_type = data.get(ATTR_TYPE)
        if sms_type is not None:
            if sms_type not in SMS_TYPES:
                raise ServiceValidationError(f"Unknown SMS type {sms_type!r}, expected one of {', '.join(SMS_TYPES)}")
            options["type"] = sms_type
        channel = data.get(ATTR_CHANNEL)
        if channel is not None:
            try:
                options["channel"] = str(cv.positive_int(channel))
            except vol.Invalid as e:
                raise ServiceValidationError(f"SMS channel must be a whole number of 0 or more, not {channel!r}") from e
        if self.smsc is not None:
            options["smsc"] = self.smsc
        return options

    def validated_numbers(self, targets: Iterable[str | int]) -> list[str]:
        """E.164 forms of every target, once each; raises without sending anything if any is unusable."""
        numbers: list[str] = []
        problems: list[str] = []
        for target in targets:
            try:
                numbers.append(self.validated_number(target))
            except ServiceValidationError as e:
                problems.append(str(e))
        if problems:
            raise ServiceValidationError(f"No SMS sent: {'; '.join(problems)}")
        return list(dict.fromkeys(numbers))

    def validated_number(self, number: str | int) -> str:
        try:
            phone_number = parse(str(number), self.region)
        except NumberParseException as e:
            hint = "" if self.region else " (no country is set in Home Assistant, so use the international +<code> form)"
            raise InvalidNumber(f"Invalid phone number {number}: {e}{hint}") from e
        if not is_valid_number(phone_number):
            raise InvalidNumber(f"Invalid phone number {number}")
        if phone_number.country_code not in self.country_codes_allowed and 0 not in self.country_codes_allowed:
            raise DisallowedNumber(f"Disallowed country code {phone_number.country_code} for {number}")
        if self.ban_premium and number_type(phone_number) in BANNED_PREMIUM_TYPES:
            raise DisallowedNumber(f"Disallowed premium rate number {number}")
        return format_number(phone_number, PhoneNumberFormat.E164)


async def async_get_service(
    hass: HomeAssistant,
    config: ConfigType,
    discovery_info: DiscoveryInfoType | None = None,
) -> MikrotikSMSNotificationService:
    await async_setup_reload_service(hass, DOMAIN, PLATFORMS)
    service = MikrotikSMSNotificationService(
        hass,
        host=config[CONF_HOST],
        modem_port=config[CONF_MODEM_PORT],
        username=config[CONF_USERNAME],
        password=config[CONF_PASSWORD],
        timeout=config[CONF_TIMEOUT],
        smsc=config.get(CONF_SMSC),
        country_codes_allowed=config[CONF_COUNTRY_CODES_ALLOWED],
        ban_premium=config[CONF_BAN_PREMIUM],
        use_ssl=config[CONF_SSL],
        verify_ssl=config[CONF_VERIFY_SSL],
        api_port=config.get(CONF_API_PORT),
    )
    if not service.use_ssl:
        _LOGGER.warning(
            "MIKROSMS Logging in to %s without SSL sends the router password unencrypted: set ssl: true", service.host
        )
    if not service.country_codes_allowed:
        _LOGGER.warning("MIKROSMS No country set in Home Assistant and no country_codes_allowed: every SMS will be refused")
    try:
        await hass.async_add_executor_job(service.validate_connection)
    except ROUTER_ERRORS as e:
        # Each send makes its own connection, so keep the service and let the router come back
        _LOGGER.warning("MIKROSMS Cannot reach MikroTik router at %s, will retry on each send: %s", service.host, _reason(e))
    return service
