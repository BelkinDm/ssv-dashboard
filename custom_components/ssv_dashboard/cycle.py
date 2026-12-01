"""Color cycle for RGB / RGBW lights (1.7.2).

One cycle for the whole house: every light in it shows the same colour and moves on together —
a new colour every 2.5 s with a 2 s transition, round the 8 colours below. A light that joins
takes the current colour at once. A light leaves the cycle when it is turned off or goes away,
when a colour is picked for it on a panel, or when Color cycle is tapped again.
Brightness and the white channel of an RGBW light stay as they are while it cycles.
The cycle is not kept over a restart.
"""
from __future__ import annotations

import colorsys
import logging
from datetime import timedelta

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
INTERVAL = timedelta(seconds=2.5)   # fixed (decided 30.11.2026)
TRANSITION = 2
# red, orange, yellow, green, turquoise, blue, violet, pink — hue, saturation
COLORS = [(0, 100), (28, 100), (52, 100), (120, 100), (180, 100), (220, 100), (270, 100), (320, 100)]
NAMES = ["Red", "Orange", "Yellow", "Green", "Turquoise", "Blue", "Violet", "Pink"]


def _rgb(h: float, s: float) -> list[int]:
    r, g, b = colorsys.hsv_to_rgb(h / 360, s / 100, 1)
    return [round(r * 255), round(g * 255), round(b * 255)]


class ColorCycle:
    """The house's one colour cycle."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.lights: set[str] = set()
        self.idx = 0
        self._timer = None
        self._watch = None

    def public(self) -> dict:
        h, s = COLORS[self.idx]
        return {"lights": sorted(self.lights), "index": self.idx, "color": NAMES[self.idx], "hs": [h, s],
                "colors": [{"name": n, "hs": list(c)} for n, c in zip(NAMES, COLORS)], "interval": INTERVAL.total_seconds()}

    # ------------------------------------------------------------------ in / out
    async def async_start(self, ids: list[str]) -> None:
        new = [e for e in ids if e.startswith("light.") and e not in self.lights]
        self.lights.update(e for e in ids if e.startswith("light."))
        if new:
            await self._send(new, 1)    # joins at the current colour
        self._rewatch()
        if self.lights and not self._timer:
            self._timer = async_track_time_interval(self.hass, self._tick, INTERVAL)

    @callback
    def stop(self, ids: list[str] | None = None) -> None:
        self.lights -= set(ids) if ids is not None else set(self.lights)
        self._rewatch()
        if not self.lights and self._timer:
            self._timer()
            self._timer = None

    @callback
    def _rewatch(self) -> None:
        if self._watch:
            self._watch()
            self._watch = None
        if self.lights:
            self._watch = async_track_state_change_event(self.hass, sorted(self.lights), self._changed)

    @callback
    def _changed(self, event: Event) -> None:
        new = event.data.get("new_state")
        if new is None or new.state in ("off", "unavailable", "unknown"):
            self.stop([event.data["entity_id"]])

    # ------------------------------------------------------------------ colour
    @callback
    def _tick(self, _now=None) -> None:
        if not self.lights:
            return
        self.idx = (self.idx + 1) % len(COLORS)
        self.hass.async_create_task(self._send(sorted(self.lights), TRANSITION))

    async def _send(self, ids: list[str], transition: float) -> None:
        h, s = COLORS[self.idx]
        rgb = _rgb(h, s)
        plain, rgbw, rgbww = [], {}, {}
        for eid in ids:
            st = self.hass.states.get(eid)
            modes = (st.attributes.get("supported_color_modes") or []) if st else []
            if "rgbw" in modes:   # keep its white channel
                w = (st.attributes.get("rgbw_color") or [0, 0, 0, 0])[3]
                rgbw.setdefault(w, []).append(eid)
            elif "rgbww" in modes:
                cw = tuple((st.attributes.get("rgbww_color") or [0, 0, 0, 0, 0])[3:5])
                rgbww.setdefault(cw, []).append(eid)
            else:
                plain.append(eid)
        calls = []
        if plain:
            calls.append({"entity_id": plain, "hs_color": [h, s]})
        for w, eids in rgbw.items():
            calls.append({"entity_id": eids, "rgbw_color": rgb + [w]})
        for cw, eids in rgbww.items():
            calls.append({"entity_id": eids, "rgbww_color": rgb + list(cw)})
        for data in calls:
            await self.hass.services.async_call("light", "turn_on", {**data, "transition": transition}, blocking=False)


# ---------------------------------------------------------------------- websocket (any signed-in user: panels)
def _cyc(hass: HomeAssistant) -> ColorCycle:
    return hass.data[DOMAIN]["cycle"]


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/cycle/get"})
@callback
def ws_cycle_get(hass, connection, msg) -> None:
    c = hass.data.get(DOMAIN, {}).get("cycle")
    connection.send_result(msg["id"], c.public() if c else None)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/cycle/start", vol.Required("entity_id"): cv.entity_ids})
@websocket_api.async_response
async def ws_cycle_start(hass, connection, msg) -> None:
    c = _cyc(hass)
    await c.async_start(msg["entity_id"])
    connection.send_result(msg["id"], c.public())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/cycle/stop", vol.Optional("entity_id"): cv.entity_ids})
@callback
def ws_cycle_stop(hass, connection, msg) -> None:
    c = _cyc(hass)
    c.stop(msg.get("entity_id"))
    connection.send_result(msg["id"], c.public())


@callback
def async_register_ws(hass: HomeAssistant) -> None:
    for cmd in (ws_cycle_get, ws_cycle_start, ws_cycle_stop):
        websocket_api.async_register_command(hass, cmd)
