"""1.8.0: Services → Request. A panel asks for a service; the installer gets a Telegram message.

The bot token and the chat id are set in the integration options (Settings → Devices & services →
SSV Dashboard → Configure), never in the code. One request per service a day, so a client who taps
twice does not send two messages. The last request of each service is kept, so every panel shows
REQUESTED with its date.
"""
from __future__ import annotations

from datetime import timedelta
import logging

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CONF_TG_CHAT, CONF_TG_TOKEN, DOMAIN

_LOGGER = logging.getLogger(__name__)
STORE_KEY = f"{DOMAIN}.requests"
COOLDOWN = timedelta(hours=24)
TG_URL = "https://api.telegram.org/bot{token}/sendMessage"


def _options(hass: HomeAssistant) -> dict:
    entries = hass.config_entries.async_entries(DOMAIN)
    return dict(entries[0].options) if entries else {}


def telegram_ready(hass: HomeAssistant) -> bool:
    o = _options(hass)
    return bool(str(o.get(CONF_TG_TOKEN) or "").strip() and str(o.get(CONF_TG_CHAT) or "").strip())


async def _store(hass: HomeAssistant) -> tuple[Store, dict]:
    data = hass.data.setdefault(DOMAIN, {})
    if "requests" not in data:
        store = Store(hass, 1, STORE_KEY)
        data["requests"] = (store, (await store.async_load()) or {})
    return data["requests"]


def message(hass: HomeAssistant, service: str, panel: str, at) -> str:
    return "\n".join([
        "SSV Dashboard · service request",
        f"Object: {hass.config.location_name or '—'}",
        "Client ID: not assigned",
        f"Service: {service}",
        f"From: {panel or '—'}",
        f"Time: {dt_util.as_local(at).strftime('%d.%m.%Y %H:%M')}",
    ])


async def async_send(hass: HomeAssistant, text: str) -> None:
    o = _options(hass)
    token, chat = str(o.get(CONF_TG_TOKEN) or "").strip(), str(o.get(CONF_TG_CHAT) or "").strip()
    if not token or not chat:
        raise ValueError("not_configured")
    session = async_get_clientsession(hass)
    async with session.post(TG_URL.format(token=token), json={"chat_id": chat, "text": text}, timeout=15) as resp:
        if resp.status != 200:
            body = await resp.text()
            _LOGGER.warning("Telegram did not take the request (%s): %s", resp.status, body[:200])
            raise ValueError("send_failed")


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/services/get"})
@websocket_api.async_response
async def ws_services_get(hass, connection, msg) -> None:
    _store_obj, reqs = await _store(hass)
    connection.send_result(msg["id"], {"requested": reqs, "telegram": telegram_ready(hass)})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/services/request",
    vol.Required("service"): vol.All(str, vol.Length(min=1, max=40)),
    vol.Required("name"): vol.All(str, vol.Length(min=1, max=80)),
    vol.Optional("panel", default=""): vol.All(str, vol.Length(max=80)),
})
@websocket_api.async_response
async def ws_services_request(hass, connection, msg) -> None:
    store, reqs = await _store(hass)
    now = dt_util.utcnow()
    last = reqs.get(msg["service"])
    if last:
        prev = dt_util.parse_datetime(last)
        if prev and now - prev < COOLDOWN:
            connection.send_result(msg["id"], {"at": last, "requested": reqs, "again": True})
            return
    try:
        await async_send(hass, message(hass, msg["name"], msg["panel"], now))
    except ValueError as err:
        connection.send_error(msg["id"], str(err), "Couldn't send. Try again later")
        return
    except Exception as err:  # noqa: BLE001 — network: the panel says try later
        _LOGGER.warning("Telegram request failed: %s", err)
        connection.send_error(msg["id"], "send_failed", "Couldn't send. Try again later")
        return
    reqs[msg["service"]] = now.isoformat()
    store.async_delay_save(lambda: reqs, 1)
    connection.send_result(msg["id"], {"at": reqs[msg["service"]], "requested": reqs})


@callback
def async_register_ws(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_services_get)
    websocket_api.async_register_command(hass, ws_services_request)
