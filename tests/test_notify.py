import threading
from collections.abc import Iterator
from unittest.mock import MagicMock, Mock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.setup import async_setup_component
from routeros_api.exceptions import RouterOsApiCommunicationError, RouterOsApiConnectionError  # type: ignore

from custom_components.mikrotik_sms.notify import (
    DisallowedNumber,
    InvalidNumber,
    MikrotikSMSNotificationService,
    fit_message,
)

POOL = "custom_components.mikrotik_sms.notify.routeros_api.RouterOsApiPool"
MOBILE = "+447400123456"
MOBILE_2 = "+447400123457"


@pytest.fixture
def pool() -> Iterator[MagicMock]:
    with patch(POOL) as pool_class:
        yield pool_class


def sms_calls(pool: MagicMock) -> list[dict]:
    resource = pool.return_value.get_api.return_value.get_resource.return_value
    return [c.args[1] for c in resource.call.call_args_list if c.args[0] == "tool/sms/send"]


def make_service(**kwargs) -> MikrotikSMSNotificationService:
    hass = Mock()
    hass.config.country = kwargs.pop("country", "GB")
    return MikrotikSMSNotificationService(hass, **{"host": "127.0.0.1", "username": "u", "password": "p", **kwargs})


def test_send_message(pool: MagicMock) -> None:
    uut = make_service(modem_port="lte5", timeout=10)
    uut.validate_connection()
    pool.assert_called_with(
        "127.0.0.1", "u", "p", port=None, plaintext_login=True, use_ssl=False, ssl_verify=True, ssl_verify_hostname=True
    )
    assert pool.return_value.socket_timeout == 10
    pool.return_value.disconnect.assert_called_once()

    uut.send_message(message="testing 123", target=[MOBILE], data={"type": "ussd", "channel": "2"})
    assert sms_calls(pool) == [
        {"port": "lte5", "phone-number": MOBILE, "message": "testing 123", "type": "ussd", "channel": "2"}
    ]
    assert pool.return_value.disconnect.call_count == 2


def test_ssl_options(pool: MagicMock) -> None:
    make_service(use_ssl=True, verify_ssl=False, api_port=18729).validate_connection()
    pool.assert_called_with(
        "127.0.0.1", "u", "p", port=18729, plaintext_login=True, use_ssl=True, ssl_verify=False, ssl_verify_hostname=False
    )


def test_bad_target_sends_nothing(pool: MagicMock) -> None:
    with pytest.raises(ServiceValidationError, match="not-a-number"):
        make_service().send_message("hi", target=[MOBILE, "not-a-number", MOBILE_2])
    assert sms_calls(pool) == []
    pool.assert_not_called()


def test_duplicate_targets_sent_once(pool: MagicMock) -> None:
    make_service().send_message("hi", target=[MOBILE, "07400 123456"])
    assert [c["phone-number"] for c in sms_calls(pool)] == [MOBILE]


@pytest.mark.parametrize(
    ("data", "match"), [({"type": "flash"}, "Unknown SMS type"), ({"channel": "abc"}, "channel"), ({"channel": -1}, "channel")]
)
def test_bad_data_rejected(pool: MagicMock, data: dict, match: str) -> None:
    with pytest.raises(ServiceValidationError, match=match):
        make_service().send_message("hi", target=[MOBILE], data=data)
    pool.assert_not_called()


def test_no_target_rejected(pool: MagicMock) -> None:
    with pytest.raises(ServiceValidationError):
        make_service().send_message("hi")


def test_login_failure_raises(pool: MagicMock) -> None:
    pool.return_value.get_api.side_effect = RouterOsApiConnectionError(OSError("unreachable"))
    with pytest.raises(HomeAssistantError, match=r"Cannot log in to MikroTik router at 127\.0\.0\.1: unreachable"):
        make_service().send_message("hi", target=[MOBILE])
    pool.return_value.disconnect.assert_called_once()


def test_refused_target_does_not_stop_others(pool: MagicMock) -> None:
    resource = pool.return_value.get_api.return_value.get_resource.return_value
    resource.call.side_effect = [RouterOsApiCommunicationError("failure: no modem", b"failure: no modem"), None]
    with pytest.raises(HomeAssistantError, match=r"refused 1 of 2 SMS: \+447400123456: failure: no modem"):
        make_service().send_message("hi", target=[MOBILE, MOBILE_2])
    assert resource.call.call_count == 2


def test_lost_connection_raises(pool: MagicMock) -> None:
    resource = pool.return_value.get_api.return_value.get_resource.return_value
    resource.call.side_effect = TimeoutError("timed out")
    with pytest.raises(HomeAssistantError, match="after sending 0 of 1 SMS: timed out"):
        make_service().send_message("hi", target=[MOBILE])
    pool.return_value.disconnect.assert_called_once()


def test_phone_number_checks() -> None:
    uut = make_service()
    assert uut.validated_number("07386404283") == "+447386404283"
    assert uut.validated_number("+447386404283") == "+447386404283"
    with pytest.raises(InvalidNumber):
        uut.validated_number("010 5932 8484 1234")
    with pytest.raises(DisallowedNumber):
        uut.validated_number("+917386404283")
    with pytest.raises(DisallowedNumber):
        uut.validated_number("090 5932 1234")
    assert uut.validated_number("0300 123 4567") == "+443001234567"  # UAN, charged as a landline

    uut = make_service(country_codes_allowed=[91, 33])
    assert uut.validated_number("+917386404283") == "+917386404283"
    with pytest.raises(DisallowedNumber):
        uut.validated_number("+33 8 10 12 34 56")  # shared cost
    assert make_service(country_codes_allowed=[33], ban_premium=False).validated_number("+33 8 10 12 34 56")


def test_unknown_country_is_not_a_wildcard() -> None:
    uut = make_service(country="AQ")
    assert uut.country_codes_allowed == []
    with pytest.raises(DisallowedNumber):
        uut.validated_number(MOBILE)


def test_no_country_needs_international_form() -> None:
    uut = make_service(country=None, country_codes_allowed=[44])
    assert uut.validated_number(MOBILE) == MOBILE
    with pytest.raises(InvalidNumber, match=r"international \+<code> form"):
        uut.validated_number("07400 123456")


def test_fit_message() -> None:
    assert fit_message("a" * 160) == "a" * 160
    assert fit_message("a" * 170) == "a" * 160
    assert fit_message("€" * 90) == "€" * 80  # extension characters take two septets
    assert fit_message("ü" * 160) == "ü" * 160  # in the GSM alphabet
    assert fit_message("ł" * 100) == "ł" * 70  # forces UCS-2
    assert fit_message("😀" * 50) == "😀" * 35  # two UTF-16 units each


NOTIFY_CONFIG = {"platform": "mikrotik_sms", "name": "mikrotik_sms", "host": "127.0.0.1", "username": "u", "password": "p"}


async def setup_notify(hass: HomeAssistant, **config) -> None:
    hass.config.country = "GB"
    assert await async_setup_component(hass, "notify", {"notify": [{**NOTIFY_CONFIG, **config}]})
    await hass.async_block_till_done()


async def test_setup_and_send_off_event_loop(hass: HomeAssistant, pool: MagicMock) -> None:
    threads: list[threading.Thread] = []

    def get_api() -> MagicMock:
        threads.append(threading.current_thread())
        return MagicMock()

    pool.return_value.get_api.side_effect = get_api
    await setup_notify(hass, country_codes_allowed="91, 43")
    assert hass.services.has_service("notify", "mikrotik_sms")
    assert hass.states.get("mikrotik_sms.configured") is None

    await hass.services.async_call("notify", "mikrotik_sms", {"message": "hi", "target": [MOBILE]}, blocking=True)
    assert len(threads) >= 2
    assert threading.main_thread() not in threads
    assert pool.return_value.socket_timeout == 20


async def test_unreachable_router_at_startup(hass: HomeAssistant, pool: MagicMock, caplog: pytest.LogCaptureFixture) -> None:
    pool.return_value.get_api.side_effect = RouterOsApiConnectionError(OSError("unreachable"))
    await setup_notify(hass)
    assert hass.services.has_service("notify", "mikrotik_sms")
    assert "will retry on each send" in caplog.text
    assert "without SSL" in caplog.text
    pool.return_value.disconnect.assert_called_once()

    with pytest.raises(HomeAssistantError, match="Cannot log in"):
        await hass.services.async_call("notify", "mikrotik_sms", {"message": "hi", "target": [MOBILE]}, blocking=True)


async def test_bad_number_reaches_caller(hass: HomeAssistant, pool: MagicMock, caplog: pytest.LogCaptureFixture) -> None:
    await setup_notify(hass, ssl=True)
    assert "without SSL" not in caplog.text
    with pytest.raises(ServiceValidationError, match="Disallowed country code 91"):
        await hass.services.async_call("notify", "mikrotik_sms", {"message": "hi", "target": ["+917386404283"]}, blocking=True)
    assert sms_calls(pool) == []


async def test_host_required(hass: HomeAssistant, pool: MagicMock) -> None:
    config = {k: v for k, v in NOTIFY_CONFIG.items() if k != "host"}
    assert await async_setup_component(hass, "notify", {"notify": [config]})
    await hass.async_block_till_done()
    assert not hass.services.has_service("notify", "mikrotik_sms")
