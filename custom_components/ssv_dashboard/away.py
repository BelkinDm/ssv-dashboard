"""I'm away and Long Term away — two house scenes for the 10″ panels (1.7.0).

I'm away        turns off everything labelled "Away" (on the entity, its device or its area).
Long Term away  turns off everything labelled "Away" too, then, while it is on:
                  * every evening switches lights on now and then for a short time, at a low
                    brightness, so the house looks lived in (lights labelled "Long Term";
                    none labelled: the Cove lights);
                  * once a week runs the air conditioners in Dry mode for a while
                    (climates labelled "Long Term" that have a Dry mode; none labelled: every AC).
                Tapping it again (or I'm home) ends it.

The owners change the settings, delete a scene, bring it back, or take it off Home on the
10″ panel. Everything is kept in .storage/ssv_dashboard.away; the plan for the evening is
made again after a restart.
"""
from __future__ import annotations

import logging
import random
import re
from datetime import datetime, timedelta

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_point_in_time, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
STORE_KEY = f"{DOMAIN}.away"
MODES = ("im_away", "long_term")
AWAY_LABEL = "away"
LONG_LABEL = "long_term"
TIME_RE = r"^([01]\d|2[0-3]):[0-5]\d$"
# what "turn off" means something for (a sensor on a device labelled Away is left alone)
OFF_DOMAINS = ("light", "switch", "climate", "fan", "media_player", "cover", "input_boolean", "humidifier", "water_heater", "remote", "valve")

DEFAULTS: dict = {
    "im_away": {"exists": True, "home": True},
    "long_term": {
        "exists": True, "home": True, "active": False, "since": None,
        # evening lights: from sunset (or HH:MM) to HH:MM, 2–4 times, 5–20 min each, 10–30 %
        "light": {"from": "sunset", "to": "23:00", "count": [2, 4], "minutes": [5, 20], "brightness": [10, 30]},
        # AC drying: once a week (0 = Monday … 6 = Sunday) in the day, for an hour
        "dry": {"day": 6, "time": "13:00", "minutes": 60},
    },
}


def _pair(lo: int, hi: int):
    return vol.All([vol.All(vol.Coerce(int), vol.Range(lo, hi))], vol.Length(min=2, max=2), lambda v: sorted(v))


SETTINGS_SCHEMA = vol.Schema({
    vol.Optional("home"): bool,
    vol.Optional("light"): vol.Schema({
        vol.Optional("from"): vol.Any("sunset", vol.Match(TIME_RE)),
        vol.Optional("to"): vol.Match(TIME_RE),
        vol.Optional("count"): _pair(1, 10),
        vol.Optional("minutes"): _pair(1, 120),
        vol.Optional("brightness"): _pair(1, 100),
    }),
    vol.Optional("dry"): vol.Schema({
        vol.Optional("day"): vol.All(vol.Coerce(int), vol.Range(0, 6)),
        vol.Optional("time"): vol.Match(TIME_RE),
        vol.Optional("minutes"): vol.All(vol.Coerce(int), vol.Range(10, 240)),
    }),
})


def labelled(hass: HomeAssistant, label: str, domains: tuple[str, ...] | None = None) -> list[str]:
    """Entities that carry <label> themselves, through their device, or through their area."""
    ereg, dreg, areg = er.async_get(hass), dr.async_get(hass), ar.async_get(hass)
    areas = {a.id for a in areg.async_list_areas() if label in (a.labels or set())}
    devs = {d.id for d in dreg.devices.values() if label in (d.labels or set()) or (d.area_id in areas)}
    out = []
    for e in ereg.entities.values():
        if e.disabled_by:
            continue
        if domains and e.domain not in domains:
            continue
        if label in (e.labels or set()) or e.device_id in devs or (e.area_id and e.area_id in areas):
            out.append(e.entity_id)
    return sorted(set(out))


def _fallback_lights(hass: HomeAssistant) -> list[str]:
    """Long Term away with no light labelled Long Term: the Cove lights (by name)."""
    out = []
    for st in hass.states.async_all("light"):
        name = f"{st.entity_id} {st.attributes.get('friendly_name', '')}"
        if re.search(r"\bcove\b|_cove|cove_", name, re.I):
            out.append(st.entity_id)
    return sorted(out)


def _fallback_ac(hass: HomeAssistant) -> list[str]:
    return labelled(hass, "ac", ("climate",))


class AwayManager:
    """Keeps the two scenes, runs them and plans the Long Term evenings."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store = Store(hass, 1, STORE_KEY)
        self.cfg: dict = {}
        self._plan: list = []      # cancel callbacks of tonight's light events
        self._lit: set[str] = set()   # lights switched on by the plan, still on
        self._unsubs: list = []
        self.tonight: list[dict] = []  # [{at, light, minutes, brightness}] — shown on the editor

    # ------------------------------------------------------------------ storage
    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        cfg: dict = {}
        for m in MODES:
            base = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS[m].items()}
            got = saved.get(m) or {}
            for k, v in got.items():
                if isinstance(base.get(k), dict) and isinstance(v, dict):
                    base[k] = {**base[k], **v}
                else:
                    base[k] = v
            cfg[m] = base
        self.cfg = cfg

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(lambda: self.cfg, 1)

    # ------------------------------------------------------------------ start / stop
    async def async_start(self) -> None:
        await self.async_load()
        self._unsubs.append(async_track_time_change(self.hass, self._noon, hour=12, minute=0, second=0))
        self._unsubs.append(async_track_time_change(self.hass, self._dry_tick, second=0))
        if self.cfg["long_term"].get("active"):
            self._plan_evening(dt_util.now())

    @callback
    def async_stop(self) -> None:
        for u in self._unsubs:
            u()
        self._unsubs.clear()
        self._cancel_plan()

    # ------------------------------------------------------------------ what the panels read
    def public(self) -> dict:
        lt = self.cfg["long_term"]
        lights = labelled(self.hass, LONG_LABEL, ("light", "switch")) or _fallback_lights(self.hass)
        acs = [e for e in (labelled(self.hass, LONG_LABEL, ("climate",)) or _fallback_ac(self.hass))
               if "dry" in ((self.hass.states.get(e).attributes.get("hvac_modes") or []) if self.hass.states.get(e) else [])]
        return {
            "im_away": {**self.cfg["im_away"], "devices": len(labelled(self.hass, AWAY_LABEL, OFF_DOMAINS))},
            "long_term": {**lt, "lights": lights, "acs": acs, "away_devices": len(labelled(self.hass, AWAY_LABEL, OFF_DOMAINS)),
                          "tonight": self.tonight, "lights_by_label": bool(labelled(self.hass, LONG_LABEL, ("light", "switch")))},
        }

    # ------------------------------------------------------------------ actions
    async def async_turn_off_away(self) -> int:
        ids = labelled(self.hass, AWAY_LABEL, OFF_DOMAINS)
        if ids:
            await self.hass.services.async_call("homeassistant", "turn_off", {"entity_id": ids}, blocking=False)
        return len(ids)

    async def async_run(self, mode: str) -> dict:
        if not self.cfg[mode].get("exists"):
            raise vol.Invalid("This scene was deleted")
        n = await self.async_turn_off_away()
        if mode == "long_term":
            lt = self.cfg["long_term"]
            lt["active"], lt["since"] = True, dt_util.now().isoformat()
            self._save()
            self._plan_evening(dt_util.now())
        self.hass.bus.async_fire(f"{DOMAIN}_away", {"mode": mode})   # 1.9.0: trigger for panel automations
        _LOGGER.info("%s: %s devices turned off", mode, n)
        return {"off": n, "active": self.cfg["long_term"]["active"]}

    async def async_end(self) -> dict:
        """Long Term away ends (tapped again / I'm home)."""
        lt = self.cfg["long_term"]
        lt["active"], lt["since"] = False, None
        self._save()
        self._cancel_plan()
        if self._lit:
            await self.hass.services.async_call("homeassistant", "turn_off", {"entity_id": sorted(self._lit)}, blocking=False)
            self._lit.clear()
        return {"active": False}

    def save(self, mode: str, settings: dict) -> None:
        d = SETTINGS_SCHEMA(settings)
        c = self.cfg[mode]
        if "home" in d:
            c["home"] = d["home"]
        if mode == "long_term":
            for k in ("light", "dry"):
                if k in d:
                    c[k] = {**c[k], **d[k]}
            if c.get("active"):
                self._plan_evening(dt_util.now())
        self._save()

    async def async_delete(self, mode: str) -> None:
        if mode == "long_term" and self.cfg["long_term"].get("active"):
            await self.async_end()
        self.cfg[mode]["exists"] = False
        self._save()

    def restore(self, mode: str) -> None:
        self.cfg[mode] = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS[mode].items()}
        self._save()

    # ------------------------------------------------------------------ the evening plan
    def _cancel_plan(self) -> None:
        for c in self._plan:
            c()
        self._plan.clear()
        self.tonight = []

    def _window(self, now: datetime) -> tuple[datetime, datetime]:
        L = self.cfg["long_term"]["light"]
        day = now.date()
        if L["from"] == "sunset":
            sun = get_astral_event_date(self.hass, "sunset", day)
            start = dt_util.as_local(sun) if sun else now.replace(hour=18, minute=0, second=0, microsecond=0)
        else:
            h, m = map(int, L["from"].split(":"))
            start = now.replace(hour=h, minute=m, second=0, microsecond=0)
        h, m = map(int, L["to"].split(":"))
        end = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if end <= start:
            end += timedelta(days=1)   # e.g. till 00:30
        return start, end

    @callback
    def _noon(self, now: datetime) -> None:
        if self.cfg["long_term"].get("active"):
            self._plan_evening(now)

    def _plan_evening(self, now: datetime) -> None:
        """Random short light-ups for tonight (or what is left of tonight)."""
        self._cancel_plan()
        lt = self.cfg["long_term"]
        if not lt.get("exists") or not lt.get("active"):
            return
        lights = labelled(self.hass, LONG_LABEL, ("light", "switch")) or _fallback_lights(self.hass)
        if not lights:
            return
        L = lt["light"]
        start, end = self._window(now)
        if now >= end:
            return
        total = (end - start).total_seconds()
        left_from = max(start, now + timedelta(seconds=30))
        left = (end - left_from).total_seconds()
        n = random.randint(*L["count"])
        n = max(1, round(n * left / total)) if left < total else n
        events = []
        for _ in range(n):
            mins = random.randint(*L["minutes"])
            span = max(0.0, left - mins * 60)
            at = left_from + timedelta(seconds=random.uniform(0, span))
            events.append({"at": at, "light": random.choice(lights), "minutes": mins, "brightness": random.randint(*L["brightness"])})
        events.sort(key=lambda e: e["at"])
        self.tonight = [{**e, "at": e["at"].isoformat()} for e in events]
        for e in events:
            self._plan.append(async_track_point_in_time(self.hass, self._light_on(e), e["at"]))

    def _light_on(self, e: dict):
        @callback
        def _fire(_now: datetime) -> None:
            eid = e["light"]
            data = {"entity_id": eid}
            if eid.startswith("light."):
                data["brightness_pct"] = e["brightness"]
                self.hass.async_create_task(self.hass.services.async_call("light", "turn_on", data, blocking=False))
            else:
                self.hass.async_create_task(self.hass.services.async_call("homeassistant", "turn_on", data, blocking=False))
            self._lit.add(eid)

            @callback
            def _off(_n: datetime) -> None:
                self._lit.discard(eid)
                if self.cfg["long_term"].get("active"):
                    self.hass.async_create_task(self.hass.services.async_call("homeassistant", "turn_off", {"entity_id": eid}, blocking=False))

            self._plan.append(async_call_later(self.hass, e["minutes"] * 60, _off))
        return _fire

    # ------------------------------------------------------------------ weekly drying
    @callback
    def _dry_tick(self, now: datetime) -> None:
        lt = self.cfg["long_term"]
        if not lt.get("exists") or not lt.get("active"):
            return
        D = lt["dry"]
        h, m = map(int, D["time"].split(":"))
        if now.weekday() != D["day"] or now.hour != h or now.minute != m:
            return
        self.hass.async_create_task(self.async_dry(D["minutes"]))

    async def async_dry(self, minutes: int) -> list[str]:
        ids = labelled(self.hass, LONG_LABEL, ("climate",)) or _fallback_ac(self.hass)
        ids = [e for e in ids if self.hass.states.get(e) and "dry" in (self.hass.states.get(e).attributes.get("hvac_modes") or [])]
        if not ids:
            return []
        await self.hass.services.async_call("climate", "set_hvac_mode", {"entity_id": ids, "hvac_mode": "dry"}, blocking=False)

        @callback
        def _off(_n: datetime) -> None:
            self.hass.async_create_task(self.hass.services.async_call("climate", "set_hvac_mode", {"entity_id": ids, "hvac_mode": "off"}, blocking=False))

        self._plan.append(async_call_later(self.hass, minutes * 60, _off))
        _LOGGER.info("Long Term away: drying %s for %s min", ", ".join(ids), minutes)
        return ids


# ---------------------------------------------------------------------- websocket (any signed-in user: panels)
def _mgr(hass: HomeAssistant) -> AwayManager:
    return hass.data[DOMAIN]["away"]


MODE = vol.In(MODES)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/away/get"})
@callback
def ws_away_get(hass, connection, msg) -> None:
    m = hass.data.get(DOMAIN, {}).get("away")
    connection.send_result(msg["id"], m.public() if m else None)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/away/run", vol.Required("mode"): MODE})
@websocket_api.async_response
async def ws_away_run(hass, connection, msg) -> None:
    m = _mgr(hass)
    if msg["mode"] == "long_term" and m.cfg["long_term"].get("active"):
        res = await m.async_end()   # tapping an active Long Term away ends it
    else:
        try:
            res = await m.async_run(msg["mode"])
        except vol.Invalid as err:
            connection.send_error(msg["id"], "deleted", str(err))
            return
    connection.send_result(msg["id"], {**res, "state": m.public()})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/away/end"})
@websocket_api.async_response
async def ws_away_end(hass, connection, msg) -> None:
    m = _mgr(hass)
    res = await m.async_end()
    connection.send_result(msg["id"], {**res, "state": m.public()})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/away/save", vol.Required("mode"): MODE, vol.Required("settings"): dict})
@callback
def ws_away_save(hass, connection, msg) -> None:
    m = _mgr(hass)
    try:
        m.save(msg["mode"], msg["settings"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid_format", str(err))
        return
    connection.send_result(msg["id"], m.public())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/away/delete", vol.Required("mode"): MODE})
@websocket_api.async_response
async def ws_away_delete(hass, connection, msg) -> None:
    m = _mgr(hass)
    await m.async_delete(msg["mode"])
    connection.send_result(msg["id"], m.public())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/away/restore", vol.Required("mode"): MODE})
@callback
def ws_away_restore(hass, connection, msg) -> None:
    m = _mgr(hass)
    m.restore(msg["mode"])
    connection.send_result(msg["id"], m.public())


@callback
def async_register_ws(hass: HomeAssistant) -> None:
    for cmd in (ws_away_get, ws_away_run, ws_away_end, ws_away_save, ws_away_delete, ws_away_restore):
        websocket_api.async_register_command(hass, cmd)
