"""1.9.0: Automations made by the people in the house — WHEN / IF / THEN on the 10″ panel, tablet and phone.

The panel sends a small model, never Home Assistant YAML; this module checks every part of it and
builds the automation itself:
  * devices only with the label Automation (sun, weather, people and the alarm panel are always offered);
  * actions only on lights, switches, climate, covers, fans and scenes — never disarm or unlock;
  * the automation is written to automations.yaml with the id ssv_auto_<…> (automations made in
    Home Assistant are never touched) and Home Assistant reloads it;
  * pause = the automation turned off (also when paused in Home Assistant);
  * the model is kept next to it; if the automation was changed in Home Assistant so that it no
    longer matches the model, the panel shows it read-only (only pause).
Accounts: one shared phone account (Notify goes to every phone app, presence = that phone) or one
account per person (Notify to all or to chosen people, presence per person) — set in the options.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import uuid

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util.file import write_utf8_file_atomic
from homeassistant.util.yaml import dump, load_yaml

from .const import ACCOUNTS_MULTI, AUTO_LABEL, CONF_ACCOUNTS, CONF_NOTIFY, DOMAIN

_LOGGER = logging.getLogger(__name__)
_LOCK = asyncio.Lock()
FILE = "automations.yaml"
ID_PREFIX = "ssv_auto_"
STORE_KEY = f"{DOMAIN}.automations"
MAX_AUTOS = 50
AWAY_EVENT = f"{DOMAIN}_away"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
RAIN = ("rainy", "pouring", "lightning-rainy", "hail", "snowy-rainy")
STORM = ("lightning", "lightning-rainy", "exceptional")
ACT_DOMAINS = {"light", "switch", "input_boolean", "fan", "climate", "cover"}
TRIG_DOMAINS = ACT_DOMAINS | {"binary_sensor", "sensor", "lock", "media_player"}
HHMM = vol.Match(r"^([01]\d|2[0-3]):[0-5]\d$")


class Bad(Exception):
    """A part of the model that cannot be built (shown on the panel)."""


# ---------------------------------------------------------------- helpers
def _opts(hass: HomeAssistant) -> dict:
    e = hass.config_entries.async_entries(DOMAIN)
    return dict(e[0].options) if e else {}


def multi(hass: HomeAssistant) -> bool:
    return _opts(hass).get(CONF_ACCOUNTS) == ACCOUNTS_MULTI


def _labelled(hass: HomeAssistant, eid: str) -> bool:
    ent = er.async_get(hass).async_get(eid)
    return ent is not None and AUTO_LABEL in (ent.labels or set())


def _dev(hass: HomeAssistant, eid, domains) -> str:
    if not isinstance(eid, str) or "." not in eid:
        raise Bad("No device chosen")
    if eid.split(".")[0] not in domains:
        raise Bad(f"{eid}: this kind of device cannot be used here")
    if hass.states.get(eid) is None:
        raise Bad(f"{eid} does not exist")
    if not _labelled(hass, eid):
        raise Bad(f"{eid} has no label Automation")
    return eid


def _num(v, lo, hi, what) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError) as err:
        raise Bad(f"{what}: not a number") from err
    if x < lo or x > hi:
        raise Bad(f"{what}: {x:g} is outside {lo:g}–{hi:g}")
    return x


def _mins(v, hi=24 * 60) -> int:
    return int(_num(v or 0, 0, hi, "Minutes"))


def _for(t: dict) -> dict:
    m = _mins(t.get("for"))
    return {"for": {"minutes": m}} if m else {}


def _hm(v, what="Time") -> str:
    try:
        HHMM(v)
    except vol.Invalid as err:
        raise Bad(f"{what}: use HH:MM") from err
    return v + ":00"


def _offset(m) -> str:
    m = int(_num(m or 0, -180, 180, "Offset"))
    s = "-" if m < 0 else ""
    m = abs(m)
    return f"{s}{m // 60:02d}:{m % 60:02d}:00"


def _weather(hass: HomeAssistant, eid=None) -> str:
    if eid and hass.states.get(eid) is not None and eid.startswith("weather."):
        return eid
    ids = sorted(hass.states.async_entity_ids("weather"))
    if not ids:
        raise Bad("No weather integration")
    return ids[0]


def _people(hass: HomeAssistant) -> list[dict]:
    out = []
    for st in sorted(hass.states.async_all("person"), key=lambda s: s.entity_id):
        out.append({"id": st.entity_id, "name": st.attributes.get("friendly_name") or st.entity_id})
    return out


def _person(hass: HomeAssistant, pid) -> str:
    ppl = [p["id"] for p in _people(hass)]
    if not ppl:
        raise Bad("No person in Home Assistant")
    if not multi(hass):
        return ppl[0]
    if pid not in ppl:
        raise Bad("Choose a person")
    return pid


def _notify_targets(hass: HomeAssistant, to) -> list[str]:
    svcs = hass.services.async_services().get("notify", {})
    apps = sorted(s for s in svcs if s.startswith("mobile_app_"))
    if not multi(hass):
        own = str(_opts(hass).get(CONF_NOTIFY) or "").strip()
        if own:
            own = own.split(".", 1)[-1]
            if own in svcs:
                return [own]
        if not apps:
            raise Bad("No phone with the Home Assistant app")
        return apps
    if to in (None, "all", []):
        if not apps:
            raise Bad("No phone with the Home Assistant app")
        return apps
    out = []
    for pid in to if isinstance(to, list) else [to]:
        st = hass.states.get(pid)
        trackers = (st.attributes.get("device_trackers") or []) if st else []
        for tr in trackers:
            svc = "mobile_app_" + tr.split(".", 1)[-1]
            if svc in svcs:
                out.append(svc)
    if not out:
        raise Bad("No phone app found for the chosen people")
    return sorted(set(out))


# ---------------------------------------------------------------- build
def _trigger(hass: HomeAssistant, t: dict, i: int) -> dict:
    k = t.get("kind")
    tid = {"id": f"t{i}"}
    if k == "device":
        eid = _dev(hass, t.get("entity"), TRIG_DOMAINS - {"sensor"})
        dom = eid.split(".")[0]
        state = t.get("state")
        if dom == "climate":
            if state == "off":
                return {**tid, "trigger": "state", "entity_id": eid, "to": "off", **_for(t)}
            if state != "on":
                raise Bad("Climate: On or Off")
            return {**tid, "trigger": "state", "entity_id": eid, "from": "off", **_for(t)}
        allowed = {"cover": ("open", "closed"), "lock": ("locked", "unlocked"), "media_player": ("playing", "paused", "idle", "off")}.get(dom, ("on", "off"))
        if state not in allowed:
            raise Bad(f"{eid}: state must be one of {', '.join(allowed)}")
        return {**tid, "trigger": "state", "entity_id": eid, "to": state, **_for(t)}
    if k == "value":
        eid = t.get("entity")
        if isinstance(eid, str) and eid.startswith("climate."):
            _dev(hass, eid, {"climate"})
            attr = t.get("attr") if t.get("attr") in ("current_temperature", "current_humidity") else "current_temperature"
        else:
            _dev(hass, eid, {"sensor"})
            attr = None
        op = t.get("op")
        if op not in ("above", "below"):
            raise Bad("Above or below")
        out = {**tid, "trigger": "numeric_state", "entity_id": eid, op: _num(t.get("value"), -50, 2000, "Value"), **_for(t)}
        if attr:
            out["attribute"] = attr
        return out
    if k == "time":
        return {**tid, "trigger": "time", "at": _hm(t.get("at"))}
    if k == "sun":
        ev = t.get("event")
        if ev not in ("sunrise", "sunset"):
            raise Bad("Sunrise or sunset")
        return {**tid, "trigger": "sun", "event": ev, "offset": _offset(t.get("offset"))}
    if k == "scene":
        eid = t.get("entity")
        if eid in ("away:im_away", "away:long_term"):
            return {**tid, "trigger": "event", "event_type": AWAY_EVENT, "event_data": {"mode": eid[5:]}}
        if not isinstance(eid, str) or eid.split(".")[0] not in ("scene", "script") or hass.states.get(eid) is None:
            raise Bad("Choose a scene")
        return {**tid, "trigger": "state", "entity_id": eid, "not_from": ["unavailable", "unknown"], "not_to": ["unavailable", "unknown"]}
    if k == "alarm":
        eid = t.get("entity")
        if not isinstance(eid, str) or not eid.startswith("alarm_control_panel.") or hass.states.get(eid) is None:
            raise Bad("Choose the alarm")
        state = t.get("state")
        if state not in ("armed_away", "armed_home", "armed_night", "disarmed", "triggered"):
            raise Bad("Alarm: armed, disarmed or triggered")
        return {**tid, "trigger": "state", "entity_id": eid, "to": state}
    if k == "presence":
        ev = t.get("event")
        if ev == "all_left" and multi(hass):
            return {**tid, "trigger": "numeric_state", "entity_id": "zone.home", "below": 1, **_for(t)}
        if ev == "someone_arrived" and multi(hass):
            return {**tid, "trigger": "numeric_state", "entity_id": "zone.home", "above": 0}
        if ev in ("left", "arrived"):
            pid = _person(hass, t.get("person"))
            return {**tid, "trigger": "state", "entity_id": pid, **({"from": "home"} if ev == "left" else {"to": "home"}), **_for(t)}
        raise Bad("Choose who came or left")
    if k == "weather":
        w = _weather(hass, t.get("entity"))
        c = t.get("cond")
        if c == "rain":
            return {**tid, "trigger": "state", "entity_id": w, "to": list(RAIN)}
        if c == "storm":
            return {**tid, "trigger": "state", "entity_id": w, "to": list(STORM)}
        if c in ("temp", "wind"):
            op = t.get("op") if t.get("op") in ("above", "below") else "above"
            return {**tid, "trigger": "numeric_state", "entity_id": w, "attribute": "temperature" if c == "temp" else "wind_speed",
                    op: _num(t.get("value"), -50, 200, "Value"), **_for(t)}
        raise Bad("Weather: rain, storm, temperature or wind")
    if k == "forecast":
        _weather(hass, t.get("entity"))
        _num(t.get("hours", 3), 1, 12, "Hours")
        return {"id": "forecast", "trigger": "time_pattern", "minutes": 0}
    raise Bad("Unknown trigger")


def _forecast_check(hass: HomeAssistant, t: dict) -> list[dict]:
    """Rain expected in about N hours: checked every hour, true once per rain spell."""
    w = _weather(hass, t.get("entity"))
    n = int(_num(t.get("hours", 3), 1, 12, "Hours"))
    rain = json.dumps(list(RAIN))
    tpl = ("{% if trigger.id != 'forecast' %}true{% else %}"
           "{% set f = (fc['" + w + "'].forecast if fc is defined and fc and '" + w + "' in fc else []) %}"
           "{% set c = f[:" + str(n) + "] | map(attribute='condition') | list %}"
           "{{ c | length >= " + str(n) + " and c[" + str(n - 1) + "] in " + rain + " and (c[:" + str(n - 1) + "] | select('in', " + rain + ") | list | length == 0)"
           + (" and states('" + w + "') not in " + rain if n == 1 else "") + " }}{% endif %}")
    return [
        {"action": "weather.get_forecasts", "target": {"entity_id": w}, "data": {"type": "hourly"}, "response_variable": "fc", "continue_on_error": True},
        {"condition": "template", "value_template": tpl},
    ]


def _condition(hass: HomeAssistant, c: dict) -> dict:
    k = c.get("kind")
    if k == "time":
        return {"condition": "time", "after": _hm(c.get("after"), "From"), "before": _hm(c.get("before"), "Till")}
    if k == "days":
        days = [d for d in (c.get("days") or []) if d in DAYS]
        if not days:
            raise Bad("Choose the days")
        return {"condition": "time", "weekday": days}
    if k == "sun":
        when = c.get("when")
        if when not in ("day", "night"):
            raise Bad("Day or night")
        return {"condition": "state", "entity_id": "sun.sun", "state": "above_horizon" if when == "day" else "below_horizon"}
    if k == "device":
        eid = _dev(hass, c.get("entity"), TRIG_DOMAINS - {"sensor"})
        state = c.get("state")
        dom = eid.split(".")[0]
        if dom == "climate":
            if state == "off":
                return {"condition": "state", "entity_id": eid, "state": "off"}
            return {"condition": "not", "conditions": [{"condition": "state", "entity_id": eid, "state": "off"}]}
        allowed = {"cover": ("open", "closed"), "lock": ("locked", "unlocked"), "media_player": ("playing", "paused", "idle", "off")}.get(dom, ("on", "off"))
        if state not in allowed:
            raise Bad(f"{eid}: state must be one of {', '.join(allowed)}")
        return {"condition": "state", "entity_id": eid, "state": state}
    if k == "value":
        eid = c.get("entity")
        out = {"condition": "numeric_state", "entity_id": eid}
        if isinstance(eid, str) and eid.startswith("climate."):
            _dev(hass, eid, {"climate"})
            out["attribute"] = c.get("attr") if c.get("attr") in ("current_temperature", "current_humidity") else "current_temperature"
        else:
            _dev(hass, eid, {"sensor"})
        op = c.get("op")
        if op not in ("above", "below"):
            raise Bad("Above or below")
        out[op] = _num(c.get("value"), -50, 2000, "Value")
        return out
    if k == "alarm":
        eid = c.get("entity")
        if not isinstance(eid, str) or not eid.startswith("alarm_control_panel.") or hass.states.get(eid) is None:
            raise Bad("Choose the alarm")
        if c.get("state") == "armed":
            return {"condition": "state", "entity_id": eid, "state": ["armed_away", "armed_home", "armed_night", "armed_vacation", "armed_custom_bypass"]}
        if c.get("state") == "disarmed":
            return {"condition": "state", "entity_id": eid, "state": "disarmed"}
        raise Bad("Alarm: armed or disarmed")
    if k == "presence":
        who = c.get("who")
        if who == "nobody_home" and multi(hass):
            return {"condition": "numeric_state", "entity_id": "zone.home", "below": 1}
        if who == "anyone_home" and multi(hass):
            return {"condition": "numeric_state", "entity_id": "zone.home", "above": 0}
        if who in ("home", "away"):
            pid = _person(hass, c.get("person"))
            return {"condition": "state", "entity_id": pid, "state": "home"} if who == "home" else {"condition": "not", "conditions": [{"condition": "state", "entity_id": pid, "state": "home"}]}
        raise Bad("Choose who is home")
    if k == "weather":
        w = _weather(hass, c.get("entity"))
        cond = c.get("cond")
        if cond == "rain":
            return {"condition": "state", "entity_id": w, "state": list(RAIN)}
        if cond == "dry":
            return {"condition": "not", "conditions": [{"condition": "state", "entity_id": w, "state": list(RAIN)}]}
        if cond == "temp":
            op = c.get("op") if c.get("op") in ("above", "below") else "above"
            return {"condition": "numeric_state", "entity_id": w, "attribute": "temperature", op: _num(c.get("value"), -50, 60, "Temperature")}
        raise Bad("Weather: rain, dry or temperature")
    raise Bad("Unknown condition")


def _action(hass: HomeAssistant, a: dict) -> dict:
    k = a.get("kind")
    if k == "scene":
        eid = a.get("entity")
        if not isinstance(eid, str) or eid.split(".")[0] not in ("scene", "script") or hass.states.get(eid) is None:
            raise Bad("Choose a scene")
        if eid.startswith("scene."):
            return {"action": f"{DOMAIN}.run_scene", "data": {"entity_id": eid}}
        return {"action": "script.turn_on", "target": {"entity_id": eid}}
    if k == "device":
        eid = _dev(hass, a.get("entity"), ACT_DOMAINS)
        dom = eid.split(".")[0]
        st = hass.states.get(eid)
        do = a.get("do")
        if dom == "light":
            if do == "off":
                return {"action": "light.turn_off", "target": {"entity_id": eid}}
            data = {}
            if a.get("brightness") not in (None, ""):
                data["brightness_pct"] = int(_num(a["brightness"], 1, 100, "Brightness"))
            return {"action": "light.turn_on", "target": {"entity_id": eid}, **({"data": data} if data else {})}
        if dom in ("switch", "input_boolean", "fan"):
            if do not in ("on", "off"):
                raise Bad("On or off")
            return {"action": f"{dom}.turn_{do}", "target": {"entity_id": eid}}
        if dom == "cover":
            if do == "open":
                return {"action": "cover.open_cover", "target": {"entity_id": eid}}
            if do == "close":
                return {"action": "cover.close_cover", "target": {"entity_id": eid}}
            if do == "position":
                return {"action": "cover.set_cover_position", "target": {"entity_id": eid}, "data": {"position": int(_num(a.get("position"), 0, 100, "Position"))}}
            raise Bad("Open, close or position")
        if dom == "climate":
            if do == "off":
                return {"action": "climate.turn_off", "target": {"entity_id": eid}}
            modes = st.attributes.get("hvac_modes") or []
            if do not in modes or do == "off":
                raise Bad(f"{eid}: mode must be one of {', '.join(m for m in modes if m != 'off')}")
            data = {"hvac_mode": do}
            if a.get("temperature") not in (None, ""):
                data["temperature"] = _num(a["temperature"], st.attributes.get("min_temp", 5), st.attributes.get("max_temp", 35), "Temperature")
            return {"action": "climate.set_temperature" if "temperature" in data else "climate.set_hvac_mode", "target": {"entity_id": eid}, "data": data}
    if k == "notify":
        msg = str(a.get("message") or "").strip()
        if not msg or len(msg) > 200:
            raise Bad("Message: 1–200 characters")
        targets = _notify_targets(hass, a.get("to"))
        if len(targets) == 1:
            return {"action": f"notify.{targets[0]}", "data": {"title": "Home", "message": msg}}
        return {"parallel": [{"action": f"notify.{s}", "data": {"title": "Home", "message": msg}} for s in targets]}
    if k == "wait":
        return {"delay": {"minutes": _mins(a.get("minutes"), 240)}}
    raise Bad("Unknown action")


MODEL = vol.Schema({
    vol.Required("name"): vol.All(str, vol.Strip, vol.Length(min=1, max=40)),
    vol.Required("when"): vol.All([dict], vol.Length(min=1, max=6)),
    vol.Optional("if", default=list): vol.All([dict], vol.Length(max=6)),
    vol.Required("then"): vol.All([dict], vol.Length(min=1, max=10)),
}, extra=vol.REMOVE_EXTRA)


def build(hass: HomeAssistant, aid: str, model: dict) -> dict:
    m = MODEL(model)
    triggers = [_trigger(hass, t, i) for i, t in enumerate(m["when"])]
    conditions = [_condition(hass, c) for c in m["if"]]
    actions: list = []
    for t in m["when"]:
        if t.get("kind") == "forecast":
            actions += _forecast_check(hass, t)
            break
    actions += [_action(hass, a) for a in m["then"]]
    return {"id": aid, "alias": m["name"], "description": "Made on the SSV panels", "mode": "single",
            "triggers": triggers, "conditions": conditions, "actions": actions}


def _hash(cfg: dict) -> str:
    return hashlib.sha1(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- file
def _read(path: str) -> list:
    if not os.path.exists(path):
        return []
    data = load_yaml(path)
    if data is None:
        return []
    if not isinstance(data, list):
        raise Bad("automations.yaml is not a list — not touching it")
    return data


def _write(path: str, data: list) -> None:
    if os.path.exists(path):
        shutil.copyfile(path, path + ".ssv_bak")
    write_utf8_file_atomic(path, dump(data) if data else "[]\n")


_INCLUDE = re.compile(r"^automation(\s+ui)?:\s*!include\s+automations\.yaml\s*$", re.M)


def yaml_ok(path: str) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            return bool(_INCLUDE.search(f.read()))
    except OSError:
        return False


class AutoStore:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store = Store(hass, 1, STORE_KEY)
        self.data: dict = {}

    async def load(self) -> None:
        self.data = (await self.store.async_load()) or {}

    def save(self) -> None:
        self.store.async_delay_save(lambda: self.data, 1)


async def _st(hass: HomeAssistant) -> AutoStore:
    d = hass.data.setdefault(DOMAIN, {})
    if "autos" not in d:
        s = AutoStore(hass)
        await s.load()
        d["autos"] = s
    return d["autos"]


def _eid(hass: HomeAssistant, aid: str) -> str | None:
    return er.async_get(hass).async_get_entity_id("automation", "automation", aid)


async def _reload(hass: HomeAssistant, aid: str | None) -> str | None:
    await hass.services.async_call("automation", "reload", blocking=True)
    if not aid:
        return None
    for _ in range(20):
        eid = _eid(hass, aid)
        if eid:
            return eid
        await asyncio.sleep(0.25)
    return None


async def async_list(hass: HomeAssistant) -> dict:
    st = await _st(hass)
    path = hass.config.path(FILE)
    try:
        items = await hass.async_add_executor_job(_read, path)
    except Bad:
        items = []
    out = []
    for it in items:
        aid = str(it.get("id", "")) if isinstance(it, dict) else ""
        if not aid.startswith(ID_PREFIX):
            continue
        rec = st.data.get(aid) or {}
        eid = _eid(hass, aid)
        state = hass.states.get(eid) if eid else None
        out.append({
            "id": aid, "entity_id": eid, "name": it.get("alias") or aid, "model": rec.get("model"),
            "readonly": not rec or rec.get("hash") != _hash(it),
            "on": bool(state and state.state == "on"),
            "last": state.attributes.get("last_triggered").isoformat() if state and state.attributes.get("last_triggered") else None,
        })
    return {"items": out, "multi": multi(hass), "people": _people(hass), "yaml": await hass.async_add_executor_job(yaml_ok, hass.config.path("configuration.yaml")),
            "weather": bool(hass.states.async_entity_ids("weather"))}


async def async_save(hass: HomeAssistant, aid: str | None, model: dict) -> dict:
    if not await hass.async_add_executor_job(yaml_ok, hass.config.path("configuration.yaml")):
        raise Bad("configuration.yaml has no automation: !include automations.yaml")
    st = await _st(hass)
    path = hass.config.path(FILE)
    async with _LOCK:
        items = await hass.async_add_executor_job(_read, path)
        if aid:
            if not str(aid).startswith(ID_PREFIX):
                raise Bad("Only automations made on the panels can be changed here")
            rec = st.data.get(aid)
            cur = next((x for x in items if isinstance(x, dict) and x.get("id") == aid), None)
            if cur is None:
                raise Bad("This automation no longer exists")
            if not rec or rec.get("hash") != _hash(cur):
                raise Bad("Changed in Home Assistant — it can only be paused here")
        else:
            if sum(1 for x in items if isinstance(x, dict) and str(x.get("id", "")).startswith(ID_PREFIX)) >= MAX_AUTOS:
                raise Bad(f"At most {MAX_AUTOS} automations")
            aid = ID_PREFIX + uuid.uuid4().hex[:10]
        cfg = build(hass, aid, model)
        items = [x for x in items if not (isinstance(x, dict) and x.get("id") == aid)] + [cfg]
        await hass.async_add_executor_job(_write, path, items)
        st.data[aid] = {"model": MODEL(model), "hash": _hash(cfg)}
        st.save()
    eid = await _reload(hass, aid)
    return {"id": aid, "entity_id": eid}


async def async_delete(hass: HomeAssistant, aid: str) -> None:
    if not str(aid).startswith(ID_PREFIX):
        raise Bad("Only automations made on the panels can be deleted here")
    st = await _st(hass)
    path = hass.config.path(FILE)
    async with _LOCK:
        items = await hass.async_add_executor_job(_read, path)
        rest = [x for x in items if not (isinstance(x, dict) and x.get("id") == aid)]
        if len(rest) == len(items):
            raise Bad("This automation no longer exists")
        await hass.async_add_executor_job(_write, path, rest)
        st.data.pop(aid, None)
        st.save()
    eid = _eid(hass, aid)
    await _reload(hass, None)
    if eid and er.async_get(hass).async_get(eid):
        er.async_get(hass).async_remove(eid)


# ---------------------------------------------------------------- websocket
def _err(connection, msg, err) -> None:
    connection.send_error(msg["id"], "invalid", str(err))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/auto/list"})
@websocket_api.async_response
async def ws_list(hass, connection, msg) -> None:
    connection.send_result(msg["id"], await async_list(hass))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/auto/save", vol.Optional("auto"): vol.Any(None, str), vol.Required("model"): dict})
@websocket_api.async_response
async def ws_save(hass, connection, msg) -> None:
    try:
        connection.send_result(msg["id"], await async_save(hass, msg.get("auto"), msg["model"]))
    except (Bad, vol.Invalid) as err:
        _err(connection, msg, err)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/auto/delete", vol.Required("auto"): str})
@websocket_api.async_response
async def ws_delete(hass, connection, msg) -> None:
    try:
        await async_delete(hass, msg["auto"])
        connection.send_result(msg["id"], {})
    except Bad as err:
        _err(connection, msg, err)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/auto/pause", vol.Required("auto"): str, vol.Required("on"): bool})
@websocket_api.async_response
async def ws_pause(hass, connection, msg) -> None:
    if not msg["auto"].startswith(ID_PREFIX) or not (eid := _eid(hass, msg["auto"])):
        _err(connection, msg, "No such automation")
        return
    await hass.services.async_call("automation", "turn_on" if msg["on"] else "turn_off", {"entity_id": eid}, blocking=True)
    connection.send_result(msg["id"], {"on": msg["on"]})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/auto/label", vol.Required("entities"): [str], vol.Required("on"): bool})
@websocket_api.require_admin
@callback
def ws_label(hass, connection, msg) -> None:
    """SSV page: tick devices for the Automation tab (label Automation on / off)."""
    reg = er.async_get(hass)
    changed = 0
    for eid in msg["entities"]:
        ent = reg.async_get(eid)
        if ent is None:
            continue
        labels = set(ent.labels or set())
        new = labels | {AUTO_LABEL} if msg["on"] else labels - {AUTO_LABEL}
        if new != labels:
            reg.async_update_entity(eid, labels=new)
            changed += 1
    connection.send_result(msg["id"], {"changed": changed})


@callback
def async_register_ws(hass: HomeAssistant) -> None:
    for cmd in (ws_list, ws_save, ws_delete, ws_pause, ws_label):
        websocket_api.async_register_command(hass, cmd)
