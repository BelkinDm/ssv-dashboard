"""Tests for SSV Dashboard: setup, files, labels, scenes, timers, websocket."""
import os

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er, label_registry as lr
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.ssv_dashboard.const import DOMAIN, LABELS


async def _setup(hass: HomeAssistant):
    with open(hass.config.path("configuration.yaml"), "w") as f:
        f.write("scene: !include scenes.yaml\n")
    with open(hass.config.path("scenes.yaml"), "w") as f:
        f.write("[]\n")
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "scene", {})
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={"timer_actions": True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_labels_sensor_panel(hass, hass_client_no_auth):
    entry = await _setup(hass)
    reg = lr.async_get(hass)
    for lid in LABELS:
        assert reg.async_get_label(lid) is not None, lid
    assert hass.states.get("sensor.ssv_time") is None   # 1.7.0: no clock entity
    assert "ssv-setup" in hass.data["frontend_panels"]

    client = await hass_client_no_auth()
    r = await client.get("/ssv_dashboard/panel.html")
    assert r.status == 200
    body = await r.text()
    ver = hass.data[DOMAIN]["version"]
    assert f"const BUILD = '{ver}';" in body
    assert r.headers["Cache-Control"] == "no-cache"
    r2 = await client.get("/ssv_dashboard/panel.html", headers={"If-None-Match": r.headers["ETag"]})
    assert r2.status == 304
    for f in ("room.html", "phone.html"):
        assert (await client.get("/ssv_dashboard/" + f)).status == 200
    js = await (await client.get("/ssv_dashboard/setup.js")).text()
    assert ver in js and "__SSV_VERSION__" not in js
    assert (await client.get("/ssv_dashboard/..%2Fmanifest.json")).status in (400, 404)
    assert (await client.get("/ssv_dashboard/secret.txt")).status == 404

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert "ssv-setup" not in hass.data["frontend_panels"]
    assert not hass.services.has_service(DOMAIN, "save_scene")
    # reload works (view registered only once)
    assert await hass.config_entries.async_setup(entry.entry_id)


async def test_ws_info_and_labels(hass, hass_ws_client):
    await _setup(hass)
    reg = lr.async_get(hass)
    reg.async_delete("curtain")
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ssv_dashboard/info"})
    r = await ws.receive_json()
    assert r["success"] and r["result"]["labels"]["curtain"] is False
    await ws.send_json({"id": 2, "type": "ssv_dashboard/create_labels"})
    r = await ws.receive_json()
    assert r["success"] and r["result"]["created"] == ["curtain"]


def _light(hass, name, labels):
    reg = er.async_get(hass)
    e = reg.async_get_or_create("light", "test", name, suggested_object_id=name)
    reg.async_update_entity(e.entity_id, labels=set(labels))
    hass.states.async_set(e.entity_id, "off", {"supported_color_modes": ["brightness"]})
    return e.entity_id


async def test_user_scenes(hass, hass_admin_user, hass_read_only_user):
    await _setup(hass)
    lamp = _light(hass, "lamp", ["scene_device"])
    pump = _light(hass, "pump", [])
    guest = Context(user_id=hass_read_only_user.id)

    # not labelled → refused
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "save_scene", {"name": "x", "entities": {pump: {"state": "on"}}},
                                       blocking=True, return_response=True, context=guest)
    # bad value → refused
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "save_scene", {"name": "x", "entities": {lamp: {"state": "on", "brightness": 999}}},
                                       blocking=True, return_response=True, context=guest)

    r = await hass.services.async_call(DOMAIN, "save_scene", {"name": "Movie", "entities": {lamp: {"state": "on", "brightness": 80}}},
                                       blocking=True, return_response=True, context=guest)
    eid = r["entity_id"]
    assert eid and eid.startswith("scene.") and r["id"].startswith("ssv_user_")
    ent = er.async_get(hass).async_get(eid)
    assert {"scene", "user_scene"} <= set(ent.labels)
    got = await hass.services.async_call(DOMAIN, "get_scene", {"scene": eid}, blocking=True, return_response=True)
    assert got["entities"][lamp] == {"state": "on", "brightness": 80}

    # another non-admin cannot delete it
    from homeassistant.auth.models import User  # noqa
    other = await hass.auth.async_create_user("other", group_ids=["system-users"])
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "delete_scene", {"scene": eid}, blocking=True, return_response=True,
                                       context=Context(user_id=other.id))
    # admin can
    await hass.services.async_call(DOMAIN, "delete_scene", {"scene": eid}, blocking=True, return_response=True,
                                   context=Context(user_id=hass_admin_user.id))
    await hass.async_block_till_done()
    assert er.async_get(hass).async_get(eid) is None
    assert open(hass.config.path("scenes.yaml")).read().strip() == "[]"
    assert os.path.exists(hass.config.path("scenes.yaml.ssv_bak"))


async def test_installer_scene_untouchable(hass):
    await _setup(hass)
    reg = er.async_get(hass)
    e = reg.async_get_or_create("scene", "homeassistant", "installer_1", suggested_object_id="welcome")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "delete_scene", {"scene": e.entity_id}, blocking=True, return_response=True)


async def test_timers(hass):
    await _setup(hass)
    hvac = async_mock_service(hass, "climate", "set_hvac_mode")
    off = async_mock_service(hass, "homeassistant", "turn_off")
    wh_off = async_mock_service(hass, "water_heater", "turn_off")
    hass.states.async_set("climate.wall_bed1", "heat")
    hass.bus.async_fire("timer.finished", {"entity_id": "timer.inex_wall_wall_bed1"})
    await hass.async_block_till_done()
    assert hvac and hvac[0].data == {"entity_id": "climate.wall_bed1", "hvac_mode": "off"}

    reg = er.async_get(hass)
    def mk(domain, oid, labels, state="on"):
        e = reg.async_get_or_create(domain, "test", oid, suggested_object_id=oid)
        reg.async_update_entity(e.entity_id, labels=set(labels))
        hass.states.async_set(e.entity_id, state)
        return e.entity_id
    t = mk("timer", "hw", ["water", "hot_water"], "idle")
    sw = mk("switch", "boiler", ["water", "hot_water"])
    wh = mk("water_heater", "tank", ["water", "hot_water"])
    mk("switch", "pump", ["water", "recirculation"])
    hass.bus.async_fire("timer.finished", {"entity_id": t})
    await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in off] == [sw]
    assert [c.data["entity_id"] for c in wh_off] == [wh]


# ---------------------------------------------------------------- 1.1
async def test_panels_and_labels(hass, hass_ws_client, hass_read_only_user):
    await _setup(hass)
    ws = await hass_ws_client(hass)
    panel = {"id": "gym", "name": "Gym", "type": "wall", "purpose": "gym", "areas": ["gym"],
             "tabs": {"water": False}, "night": {"enabled": False}}
    await ws.send_json({"id": 1, "type": "ssv_dashboard/panels/save", "panel": panel})
    r = await ws.receive_json()
    assert r["success"], r
    assert r["result"]["label"] == "panel_gym"
    lab = lr.async_get(hass).async_get_label("panel_gym")
    assert lab is not None and lab.name == "Panel Gym"

    await ws.send_json({"id": 2, "type": "ssv_dashboard/panel/get", "panel": "gym"})
    r = await ws.receive_json()
    assert r["result"]["areas"] == ["gym"] and r["result"]["tabs"] == {"water": False}
    assert r["result"]["runs"] == {}

    # rename keeps the label id
    await ws.send_json({"id": 3, "type": "ssv_dashboard/panels/save", "panel": {**panel, "name": "Fitness"}})
    assert (await ws.receive_json())["success"]
    assert lr.async_get(hass).async_get_label("panel_gym").name == "Panel Fitness"

    # bad id refused
    await ws.send_json({"id": 4, "type": "ssv_dashboard/panels/save", "panel": {**panel, "id": "Bad Id"}})
    assert not (await ws.receive_json())["success"]

    await ws.send_json({"id": 5, "type": "ssv_dashboard/panels/list"})
    r = await ws.receive_json()
    assert [p["id"] for p in r["result"]["panels"]] == ["gym"]

    await ws.send_json({"id": 6, "type": "ssv_dashboard/info"})
    r = await ws.receive_json()
    keys = {c["key"]: c["ok"] for c in r["result"]["checks"]}
    assert keys["scene_yaml"] is True and keys["scheduler"] is False


async def test_timers_made_on_save(hass, hass_ws_client):
    assert await async_setup_component(hass, "timer", {})
    await _setup(hass)
    reg = er.async_get(hass)
    wall = reg.async_get_or_create("climate", "test", "wall1", suggested_object_id="bath_wall")
    reg.async_update_entity(wall.entity_id, labels={"heated_wall"})
    ufh = reg.async_get_or_create("climate", "test", "ufh1", suggested_object_id="bed_floor")
    reg.async_update_entity(ufh.entity_id, labels={"ufh"})
    sw = reg.async_get_or_create("switch", "test", "boiler", suggested_object_id="boiler")
    reg.async_update_entity(sw.entity_id, labels={"water", "hot_water"})
    await hass.async_block_till_done()
    # nothing is made until Save
    assert hass.states.get("timer.ssv_wall_bath_wall") is None
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ssv_dashboard/timers/list"})
    items = {c["key"]: c for c in (await ws.receive_json())["result"]["items"]}
    assert set(items) == {"climate.bath_wall", "fn:hot_water"}   # 1.5.1: floor heating has no Run timers
    assert all(c["new"] and not c["chosen"] for c in items.values())

    await ws.send_json({"id": 2, "type": "ssv_dashboard/timers/save", "timers": {
        "climate.bath_wall": {"runs": [60, 120]}, "climate.bed_floor": {"runs": [30]}, "fn:hot_water": {"runs": [60, 90]}}})
    r = await ws.receive_json()
    assert r["success"], r
    await hass.async_block_till_done()
    assert hass.states.get("timer.ssv_wall_bath_wall").attributes["duration"] == "2:00:00"
    assert hass.states.get("timer.ssv_ufh_bed_floor") is None
    t = reg.async_get("timer.ssv_water_hot_water")
    assert t is not None and {"water", "hot_water"} <= set(t.labels)

    # the panels get the buttons
    await ws.send_json({"id": 3, "type": "ssv_dashboard/panels/save", "panel": {"id": "bed", "name": "Bedroom 3", "type": "room", "areas": ["bedroom_3"]}})
    assert (await ws.receive_json())["success"]
    await ws.send_json({"id": 4, "type": "ssv_dashboard/panel/get", "panel": "bed"})
    runs = (await ws.receive_json())["result"]["runs"]
    assert runs["climate.bath_wall"] == [60, 120] and runs["fn:hot_water"] == [60, 90]

    # untick + Save removes our timer; seen candidates are no longer "new"
    await ws.send_json({"id": 5, "type": "ssv_dashboard/timers/save", "timers": {"fn:hot_water": {"runs": [60]}}})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    assert hass.states.get("timer.ssv_wall_bath_wall") is None
    assert hass.states.get("timer.ssv_water_hot_water") is not None
    await ws.send_json({"id": 6, "type": "ssv_dashboard/timers/list"})
    items = {c["key"]: c for c in (await ws.receive_json())["result"]["items"]}
    assert not items["climate.bath_wall"]["new"] and not items["climate.bath_wall"]["chosen"]


async def test_ufh_timer_turns_off(hass):
    await _setup(hass)
    hvac = async_mock_service(hass, "climate", "set_hvac_mode")
    hass.states.async_set("climate.bed_floor", "heat")
    hass.bus.async_fire("timer.finished", {"entity_id": "timer.ssv_ufh_bed_floor"})
    await hass.async_block_till_done()
    assert hvac and hvac[0].data == {"entity_id": "climate.bed_floor", "hvac_mode": "off"}


async def test_label_style_and_attached_rooms(hass, hass_ws_client):
    reg = lr.async_get(hass)
    old = reg.async_create("T H")  # made by 1.0 / by hand
    assert old.label_id == "t_h"
    await _setup(hass)
    assert reg.async_get_label("t_h").name == "Temperature Humidity"
    assert reg.async_get_label("ac").name == "AC"
    for lab in reg.async_list_labels():
        assert "_" not in lab.name and "·" not in lab.name, lab.name
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ssv_dashboard/panels/save", "panel": {
        "id": "bedroom_3", "name": "bedroom 3", "type": "room", "areas": ["bedroom_3"],
        "attached": [{"key": "wc", "name": "wc"}, {"key": "shower", "name": "Shower", "area": "shower_3"}]}})
    r = await ws.receive_json()
    assert r["success"], r
    assert r["result"]["labels"] == ["panel_bedroom_3", "panel_bedroom_3_wc", "panel_bedroom_3_shower"]
    assert reg.async_get_label("panel_bedroom_3").name == "Panel Bedroom 3"
    assert reg.async_get_label("panel_bedroom_3_wc").name == "Panel Bedroom 3 WC"


async def test_update_notice(hass, hass_ws_client):
    from homeassistant.components import persistent_notification as pn
    await _setup(hass)
    ereg = er.async_get(hass)
    e = ereg.async_get_or_create("update", "hacs", "123", suggested_object_id="ssv_dashboard_update")
    hass.states.async_set(e.entity_id, "on", {"installed_version": "1.1.0", "latest_version": "1.2.0"})
    await hass.async_block_till_done()
    notes = pn._async_get_or_create_notifications(hass) if hasattr(pn, "_async_get_or_create_notifications") else hass.data.get(pn.DOMAIN, {})
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ssv_dashboard/info"})
    info = (await ws.receive_json())["result"]["update"]
    assert info == {"entity_id": e.entity_id, "available": True, "installed": "1.1.0", "latest": "1.2.0"}
    assert any("ssv_dashboard_update" in str(k) for k in notes), notes


async def test_room_panel_wc_and_labels_list(hass, hass_ws_client):
    """A room panel always gets Panel <Name> WC; the Labels list shows base and panel labels."""
    await _setup(hass)
    reg = lr.async_get(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ssv_dashboard/panels/save", "panel": {
        "id": "master", "name": "Master Bedroom", "type": "room", "areas": ["master"],
        "attached": [{"key": "balcony", "name": "Balcony"}]}})
    r = await ws.receive_json()
    assert r["success"], r
    assert r["result"]["labels"] == ["panel_master", "panel_master_balcony", "panel_master_wc"]
    assert reg.async_get_label("panel_master_wc").name == "Panel Master Bedroom WC"
    ent = er.async_get(hass).async_get_or_create("light", "demo", "wc1", suggested_object_id="master_wc")
    er.async_get(hass).async_update_entity(ent.entity_id, labels={"light", "panel_master_wc"})
    await ws.send_json({"id": 2, "type": "ssv_dashboard/labels/list"})
    r = await ws.receive_json()
    assert r["success"], r
    rows = {x["id"]: x for x in r["result"]["labels"]}
    assert rows["heated_wall"]["name"] == "Heated Wall" and rows["heated_wall"]["group"] == "base" and rows["heated_wall"]["use"]
    assert rows["panel_master_wc"]["group"] == "panel" and rows["panel_master_wc"]["entities"] == 1
    assert rows["panel_master"]["name"] == "Panel Master Bedroom"
    assert rows["light"]["entities"] >= 1


async def test_room_labels_made_with_panel(hass, hass_ws_client):
    """Saving a panel makes the room labels of its areas (id = area id) and lists them."""
    from homeassistant.helpers import area_registry as ar
    await _setup(hass)
    area = ar.async_get(hass).async_create("Bedroom 1")
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ssv_dashboard/panels/save", "panel": {
        "id": "bedroom_1", "name": "Bedroom 1", "type": "room", "areas": [area.id]}})
    r = await ws.receive_json()
    assert r["success"], r
    assert area.id in r["result"]["labels"]
    assert lr.async_get(hass).async_get_label(area.id).name == "Bedroom 1"
    await ws.send_json({"id": 2, "type": "ssv_dashboard/labels/list"})
    rows = {x["id"]: x for x in (await ws.receive_json())["result"]["labels"]}
    assert rows[area.id]["group"] == "room"


async def test_scene_timing_panels_home_and_run(hass, hass_ws_client, hass_read_only_user):
    """1.3: each device on its own timer, panels and Home chosen by check boxes, run_scene."""
    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed
    await _setup(hass)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/panels/save", "panel": {"id": "living", "name": "Living", "type": "wall"}})
    assert (await client.receive_json())["success"]
    lamp = _light(hass, "lamp", ["scene_device"])
    fan = _light(hass, "fanlight", ["scene_device"])
    applied = async_mock_service(hass, "scene", "apply")
    guest = Context(user_id=hass_read_only_user.id)
    r = await hass.services.async_call(DOMAIN, "save_scene", {
        "name": "Bath", "entities": {lamp: {"state": "on", "brightness": 120}, fan: {"state": "on"}},
        "timing": {lamp: {"delay": 0, "back": 5, "back_to": "off"}, fan: {"delay": 60}},
        "panels": ["living", "nope"], "home": True}, blocking=True, return_response=True, context=guest)
    eid = r["entity_id"]
    labels = set(er.async_get(hass).async_get(eid).labels)
    assert {"scene", "user_scene", "home", "panel_living"} <= labels and "panel_nope" not in labels
    got = await hass.services.async_call(DOMAIN, "get_scene", {"scene": eid}, blocking=True, return_response=True)
    assert got["panels"] == ["living"] and got["home"] is True
    assert got["timing"][lamp]["back"] == 5 and got["timing"][fan]["delay"] == 60

    # names of the panels: any signed-in user (the scene editor on a panel)
    await client.send_json({"id": 2, "type": f"{DOMAIN}/panels/names"})
    assert (await client.receive_json())["result"]["panels"] == [{"id": "living", "name": "Living", "type": "wall"}]

    await hass.services.async_call(DOMAIN, "run_scene", {"entity_id": eid}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert [list(c.data["entities"]) for c in applied] == [[lamp]]           # lamp now, fan waits a minute
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61)); await hass.async_block_till_done()
    assert list(applied[-1].data["entities"]) == [fan]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6)); await hass.async_block_till_done()
    assert applied[-1].data["entities"] == {lamp: {"state": "off"}}          # lamp goes back to off after 5 min

    # untick Home and the panel → labels removed again
    await hass.services.async_call(DOMAIN, "save_scene", {"scene": eid, "name": "Bath", "entities": {lamp: {"state": "on"}},
        "timing": {}, "panels": [], "home": False}, blocking=True, return_response=True, context=guest)
    labels = set(er.async_get(hass).async_get(eid).labels)
    assert "home" not in labels and "panel_living" not in labels
    got = await hass.services.async_call(DOMAIN, "get_scene", {"scene": eid}, blocking=True, return_response=True)
    assert got["timing"] == {}


async def test_ping_loader_and_start_file(hass, hass_client_no_auth, hass_ws_client):
    """1.3: ping.png for the tablet start file, the loader in /config/www/ssv, start.html template."""
    await _setup(hass)
    client = await hass_client_no_auth()
    r = await client.get("/ssv_dashboard/ping.png")
    assert r.status == 200 and r.headers["Content-Type"].startswith("image/png") and r.headers["Access-Control-Allow-Origin"] == "*"
    r = await client.get("/ssv_dashboard/start.html")
    body = await r.text()
    assert r.status == 200 and "__HA__" in body and "ping.png" in body
    assert os.path.exists(hass.config.path("www/ssv/loader.html"))
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/info"})
    res = (await ws.receive_json())["result"]
    assert "loader" in res and "internal_url" in res


async def test_label_colours(hass, hass_ws_client):
    """1.3.1: labels get a colour by group; a colour chosen by hand stays."""
    reg = lr.async_get(hass)
    reg.async_create("cctv", color="pink")          # made by hand before SSV
    await _setup(hass)
    assert reg.async_get_label("light").color == "yellow"
    assert reg.async_get_label("ac").color == "orange"
    assert reg.async_get_label("curtain").color == "purple"
    assert reg.async_get_label("scene").color == "green"
    assert reg.async_get_label("water").color == "blue"
    assert reg.async_get_label("home").color == "brown"
    assert reg.async_get_label("cctv").color == "pink"
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/panels/save", "panel": {"id": "gym", "name": "Gym", "type": "wall"}})
    assert (await client.receive_json())["success"]
    assert reg.async_get_label("panel_gym").color == "teal"
    await client.send_json({"id": 2, "type": f"{DOMAIN}/labels/list"})
    rows = {r["id"]: r for r in (await client.receive_json())["result"]["labels"]}
    assert rows["light"]["color"] == "yellow" and rows["panel_gym"]["color"] == "teal"


async def test_relay_floor_heating_thermostat(hass, hass_ws_client):
    """1.4: floor heating on a relay; Make thermostat = HA Generic Thermostat (relay + room sensor)."""
    from homeassistant.helpers import area_registry as ar
    await _setup(hass)
    area = ar.async_get(hass).async_create("Bedroom 2")
    reg = er.async_get(hass)
    relay = reg.async_get_or_create("switch", "test", "ufh_valve", suggested_object_id="bedroom_2_ufh")
    reg.async_update_entity(relay.entity_id, labels={"ufh", "bedroom_2"}, area_id=area.id)
    hass.states.async_set(relay.entity_id, "off")
    sen = reg.async_get_or_create("sensor", "test", "t2", suggested_object_id="bedroom_2_temperature")
    reg.async_update_entity(sen.entity_id, labels={"t_h"}, area_id=area.id)
    hass.states.async_set(sen.entity_id, "20.5", {"device_class": "temperature", "unit_of_measurement": "°C"})
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": f"{DOMAIN}/thermostats/list"})
    items = (await client.receive_json())["result"]["items"]
    assert items == [{"relay": relay.entity_id, "name": items[0]["name"], "area": area.id, "area_name": "Bedroom 2",
                      "sensors": [sen.entity_id], "thermostat": None}]
    await client.send_json({"id": 2, "type": f"{DOMAIN}/thermostats/make", "relay": relay.entity_id, "sensor": sen.entity_id})
    res = await client.receive_json()
    assert res["success"], res
    climate = res["result"]["climate"]
    await hass.async_block_till_done()
    ce = reg.async_get(climate)
    assert {"climate", "ufh", "bedroom_2"} <= set(ce.labels) and ce.area_id == area.id
    assert "no_panel" in reg.async_get(relay.entity_id).labels
    st = hass.states.get(climate)
    assert st is not None and st.attributes["min_temp"] == 16 and st.attributes["max_temp"] == 35
    # second time: the same thermostat, not a new one
    await client.send_json({"id": 3, "type": f"{DOMAIN}/thermostats/make", "relay": relay.entity_id, "sensor": sen.entity_id})
    assert (await client.receive_json())["result"]["climate"] == climate
    await client.send_json({"id": 4, "type": f"{DOMAIN}/thermostats/list"})
    assert (await client.receive_json())["result"]["items"][0]["thermostat"] == climate
    # 1.6.1: step 1 °C, hysteresis 3 °C
    assert st.attributes.get("target_temp_step") == 1
    gt = hass.config_entries.async_entries("generic_thermostat")[0]
    assert gt.options["cold_tolerance"] == 2 and gt.options["hot_tolerance"] == 0
    # a thermostat SSV made before 1.6.1 gets them once at start
    from custom_components.ssv_dashboard.thermostats import THERMO_FLAG, async_migrate_thermostats
    hass.config_entries.async_update_entry(gt, options={**gt.options, "cold_tolerance": 0.3, "hot_tolerance": 0.3, "target_temp_step": "0.5"})
    store = hass.data[DOMAIN]["panels"]
    store.flags = [f for f in store.flags if f != THERMO_FLAG]
    assert await async_migrate_thermostats(hass, store) == 1
    await hass.async_block_till_done()
    assert gt.options["cold_tolerance"] == 2 and gt.options["target_temp_step"] == 1
    assert hass.states.get(climate).attributes.get("target_temp_step") == 1
    assert await async_migrate_thermostats(hass, store) == 0   # only once
    # 1.6.4: thermostats made with 16–28 °C get 16–35 °C once
    from custom_components.ssv_dashboard.thermostats import RANGE_FLAG, async_migrate_thermostat_range
    hass.config_entries.async_update_entry(gt, options={**gt.options, "max_temp": 28.0, "cold_tolerance": 3.0, "hot_tolerance": 3.0})
    store.flags = [f for f in store.flags if f != RANGE_FLAG]
    assert await async_migrate_thermostat_range(hass, store) == 1
    await hass.async_block_till_done()
    assert hass.states.get(climate).attributes["max_temp"] == 35
    assert gt.options["cold_tolerance"] == 2 and gt.options["hot_tolerance"] == 0
    assert await async_migrate_thermostat_range(hass, store) == 0
    # 1.6.5: named "UFH <Room>"; an old "<Room> floor heating" is renamed once
    assert hass.states.get(climate).name == "UFH Bedroom 2"
    from custom_components.ssv_dashboard.thermostats import NAME_FLAG, async_rename_thermostats
    reg.async_update_entity(climate, name="Bedroom 2 floor heating")
    reg.async_update_entity(climate, name=None)
    hass.states.async_set(climate, hass.states.get(climate).state, {**hass.states.get(climate).attributes, "friendly_name": "Bedroom 2 floor heating"})
    store.flags = [f for f in store.flags if f != NAME_FLAG]
    assert await async_rename_thermostats(hass, store) == 1
    assert reg.async_get(climate).name == "UFH Bedroom 2"
    reg.async_update_entity(climate, name="My floor")   # a name typed by hand is never touched
    store.flags = [f for f in store.flags if f != NAME_FLAG]
    assert await async_rename_thermostats(hass, store) == 0
    # 1.6.4: room 22.5 °C, floor switched on at 23 °C -> SSV opens the valve at once
    from pytest_homeassistant_custom_component.common import async_mock_service
    calls = async_mock_service(hass, "homeassistant", "turn_on")
    hass.states.async_set(sen.entity_id, "22.5", {"device_class": "temperature", "unit_of_measurement": "°C"})
    hass.states.async_set(relay.entity_id, "off")
    await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": climate, "hvac_mode": "off"}, blocking=True)
    await hass.services.async_call("climate", "set_temperature", {"entity_id": climate, "temperature": 23}, blocking=True)
    calls.clear()
    await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": climate, "hvac_mode": "heat"}, blocking=True)
    await hass.async_block_till_done()
    assert any(relay.entity_id in str(c.data.get("entity_id")) for c in calls), calls


async def test_no_inex_objects_after_start(hass):
    """1.5: timers inex_… are replaced by ssv_… (same duration and labels), user scenes inex_user_… get ssv_user_…."""
    assert await async_setup_component(hass, "timer", {})
    from custom_components.ssv_dashboard.timers import _timer_collection
    coll = _timer_collection(hass)
    await coll.async_create_item({"name": "inex_water_hot_water", "duration": "01:30:00", "restore": True})
    await hass.async_block_till_done()
    reg = er.async_get(hass)
    reg.async_update_entity("timer.inex_water_hot_water", labels={"water", "hot_water"})
    with open(hass.config.path("scenes.yaml"), "w") as f:
        f.write("- id: inex_user_abc\n  name: Evening\n  entities:\n    light.lamp:\n      state: 'on'\n")
    old = reg.async_get_or_create("scene", "homeassistant", "inex_user_abc", suggested_object_id="evening")
    reg.async_update_entity(old.entity_id, labels={"scene", "user_scene", "home"})
    # _setup writes an empty scenes.yaml — do the same steps here without it
    with open(hass.config.path("configuration.yaml"), "w") as f:
        f.write("scene: !include scenes.yaml\n")
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "scene", {})
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={"timer_actions": True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("timer.inex_water_hot_water") is None
    new = hass.states.get("timer.ssv_water_hot_water")
    assert new is not None and new.attributes["duration"] == "1:30:00"
    assert {"water", "hot_water"} <= set(reg.async_get("timer.ssv_water_hot_water").labels)
    assert "inex" not in open(hass.config.path("scenes.yaml")).read()
    ent = reg.async_get(old.entity_id)
    assert ent.unique_id == "ssv_user_abc" and "home" in ent.labels


async def test_deleted_scene_gone_everywhere(hass, hass_ws_client, hass_admin_user):
    """1.7.0: a deleted user scene leaves no state behind (the 4″ panels showed it) and no place on any panel."""
    await _setup(hass)
    lamp = _light(hass, "lamp", ["scene_device"])
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/panels/save", "panel": {"id": "bed1", "name": "Bedroom 1", "type": "room"}})
    assert (await ws.receive_json())["success"]
    r = await hass.services.async_call(DOMAIN, "save_scene", {"name": "Read", "entities": {lamp: {"state": "on"}}},
                                       blocking=True, return_response=True)
    eid = r["entity_id"]
    st = hass.data[DOMAIN]["panels"]
    st.panels["bed1"]["scenes"] = {"places": 2, "order": [eid, "scene.other"]}
    await hass.services.async_call(DOMAIN, "delete_scene", {"scene": eid}, blocking=True, return_response=True,
                                   context=Context(user_id=hass_admin_user.id))
    await hass.async_block_till_done()
    assert hass.states.get(eid) is None
    assert st.panels["bed1"]["scenes"]["order"] == ["scene.other"]


async def test_time_sensor_entry_removed(hass):
    """1.7.0: the old sensor.ssv_time entry is dropped at start."""
    reg = er.async_get(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={"timer_actions": True})
    entry.add_to_hass(hass)
    reg.async_get_or_create("sensor", DOMAIN, f"{entry.entry_id}_time", suggested_object_id="ssv_time", config_entry=entry)
    with open(hass.config.path("configuration.yaml"), "w") as f:
        f.write("scene: !include scenes.yaml\n")
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "scene", {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert reg.async_get("sensor.ssv_time") is None


async def test_away_scenes(hass, hass_ws_client):
    """1.7.0: I'm away turns off what is labelled Away; Long Term away plans evening lights and drying, ends on a second tap."""
    from datetime import datetime
    from homeassistant.util import dt as dt_util
    from custom_components.ssv_dashboard.away import labelled

    await _setup(hass)
    off = async_mock_service(hass, "homeassistant", "turn_off")
    on = async_mock_service(hass, "light", "turn_on")
    mode = async_mock_service(hass, "climate", "set_hvac_mode")
    reg = er.async_get(hass)
    tv = reg.async_get_or_create("switch", "test", "tv", suggested_object_id="tv")
    reg.async_update_entity(tv.entity_id, labels={"away"})
    hass.states.async_set(tv.entity_id, "on")
    cove = reg.async_get_or_create("light", "test", "cove", suggested_object_id="living_cove")
    hass.states.async_set(cove.entity_id, "off", {"friendly_name": "Living Cove"})
    ac = reg.async_get_or_create("climate", "test", "ac1", suggested_object_id="ac_living")
    reg.async_update_entity(ac.entity_id, labels={"ac"})
    hass.states.async_set(ac.entity_id, "off", {"hvac_modes": ["off", "cool", "dry"]})
    assert labelled(hass, "away") == [tv.entity_id]

    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/away/get"})
    st = (await ws.receive_json())["result"]
    assert st["im_away"]["exists"] and st["im_away"]["devices"] == 1
    assert st["long_term"]["lights"] == [cove.entity_id] and st["long_term"]["acs"] == [ac.entity_id]   # no Long Term label: Cove lights, every AC

    await ws.send_json({"id": 2, "type": f"{DOMAIN}/away/run", "mode": "im_away"})
    r = (await ws.receive_json())["result"]
    await hass.async_block_till_done()
    assert r["off"] == 1 and off[-1].data["entity_id"] == [tv.entity_id]

    # settings: fixed window 18:00–20:00, exactly 2 times, 10 min, 20 %; drying on Wednesday 15:05 for 30 min
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/away/save", "mode": "long_term", "settings": {
        "home": False, "light": {"from": "18:00", "to": "20:00", "count": [2, 2], "minutes": [10, 10], "brightness": [20, 20]},
        "dry": {"day": 2, "time": "15:05", "minutes": 30}}})
    st = (await ws.receive_json())["result"]
    assert st["long_term"]["home"] is False and st["long_term"]["light"]["count"] == [2, 2]
    await ws.send_json({"id": 4, "type": f"{DOMAIN}/away/save", "mode": "long_term", "settings": {"light": {"to": "25:00"}}})
    assert not (await ws.receive_json())["success"]

    await ws.send_json({"id": 5, "type": f"{DOMAIN}/away/run", "mode": "long_term"})
    r = (await ws.receive_json())["result"]
    assert r["active"] is True

    # the plan for an afternoon: 2 light-ups between 18:00 and 20:00, the cove at 20 %
    m = hass.data[DOMAIN]["away"]
    tz = dt_util.get_default_time_zone()
    m._plan_evening(datetime(2026, 12, 2, 15, 0, tzinfo=tz))
    assert len(m.tonight) == 2
    for p in m.tonight:
        at = datetime.fromisoformat(p["at"])
        assert p["light"] == cove.entity_id and p["brightness"] == 20 and p["minutes"] == 10
        assert datetime(2026, 12, 2, 18, 0, tzinfo=tz) <= at <= datetime(2026, 12, 2, 19, 50, tzinfo=tz)
    # half the window gone: fewer light-ups, never before now
    m._plan_evening(datetime(2026, 12, 2, 19, 0, tzinfo=tz))
    assert 1 <= len(m.tonight) <= 2 and all(datetime.fromisoformat(p["at"]) >= datetime(2026, 12, 2, 19, 0, tzinfo=tz) for p in m.tonight)
    # after the window: nothing tonight
    m._plan_evening(datetime(2026, 12, 2, 21, 0, tzinfo=tz))
    assert m.tonight == []

    # a light-up fires
    m._light_on({"light": cove.entity_id, "minutes": 10, "brightness": 20})(dt_util.now())
    await hass.async_block_till_done()
    assert on[-1].data == {"entity_id": cove.entity_id, "brightness_pct": 20}

    # drying: only on the chosen day and minute
    m._dry_tick(datetime(2026, 12, 3, 15, 5, tzinfo=tz))   # Thursday
    await hass.async_block_till_done()
    assert not mode
    m._dry_tick(datetime(2026, 12, 2, 15, 5, tzinfo=tz))   # Wednesday 15:05
    await hass.async_block_till_done()
    assert mode[-1].data == {"entity_id": [ac.entity_id], "hvac_mode": "dry"}

    # a second tap ends it, and the lights it switched on go off
    await ws.send_json({"id": 6, "type": f"{DOMAIN}/away/run", "mode": "long_term"})
    r = (await ws.receive_json())["result"]
    await hass.async_block_till_done()
    assert r["active"] is False and r["state"]["long_term"]["tonight"] == []
    assert off[-1].data["entity_id"] == [cove.entity_id]

    # delete and bring back
    await ws.send_json({"id": 7, "type": f"{DOMAIN}/away/delete", "mode": "im_away"})
    assert (await ws.receive_json())["result"]["im_away"]["exists"] is False
    await ws.send_json({"id": 8, "type": f"{DOMAIN}/away/run", "mode": "im_away"})
    assert not (await ws.receive_json())["success"]
    await ws.send_json({"id": 9, "type": f"{DOMAIN}/away/restore", "mode": "im_away"})
    assert (await ws.receive_json())["result"]["im_away"]["exists"] is True


async def test_color_cycle(hass, hass_ws_client):
    """1.7.2: one cycle for the house — same colour on every light, RGBW keeps its white, off = out of the cycle."""
    await _setup(hass)
    on = async_mock_service(hass, "light", "turn_on")
    hass.states.async_set("light.cove", "on", {"supported_color_modes": ["hs"], "hs_color": [270, 100]})
    hass.states.async_set("light.pool", "on", {"supported_color_modes": ["rgbw"], "rgbw_color": [0, 0, 255, 77]})
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/cycle/start", "entity_id": ["light.cove"]})
    r = (await ws.receive_json())["result"]
    await hass.async_block_till_done()
    assert r["lights"] == ["light.cove"] and on[-1].data["hs_color"] == [0, 100]   # joins at the current colour (red)
    c = hass.data[DOMAIN]["cycle"]
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/cycle/start", "entity_id": ["light.pool"]})
    await ws.receive_json()
    await hass.async_block_till_done()
    assert on[-1].data["rgbw_color"] == [255, 0, 0, 77]   # white channel kept
    n = len(on)
    c._tick()
    await hass.async_block_till_done()
    sent = on[n:]
    assert {tuple(x.data["entity_id"]) for x in sent} == {("light.cove",), ("light.pool",)}
    assert all(x.data["transition"] == 2 for x in sent) and c.public()["color"] == "Orange"
    hass.states.async_set("light.cove", "off")
    await hass.async_block_till_done()
    assert c.lights == {"light.pool"}
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/cycle/stop", "entity_id": ["light.pool"]})
    assert (await ws.receive_json())["result"]["lights"] == []
    assert c._timer is None


async def test_services_demo_and_telegram_request(hass, hass_ws_client, hass_client_no_auth, aioclient_mock):
    """1.8.0: demo pictures are served; Request sends one Telegram message a day per service."""
    entry = await _setup(hass)
    client = await hass_client_no_auth()
    r = await client.get("/ssv_dashboard/demo_curtains.jpg")
    assert r.status == 200 and r.content_type == "image/jpeg"
    body = await (await client.get("/ssv_dashboard/panel.html")).text()
    assert "ssv_dashboard/services/request" in body and "data-svcdemo" in body and "data-sinfo" in body

    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/services/get"})
    msg = await ws.receive_json()
    assert msg["success"] and msg["result"] == {"requested": {}, "telegram": False}

    # not set up yet → an error the panel turns into "Couldn't send"
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/services/request", "service": "cctv", "name": "CCTV", "panel": "Living"})
    msg = await ws.receive_json()
    assert not msg["success"] and msg["error"]["code"] == "not_configured"

    hass.config_entries.async_update_entry(entry, options={**entry.options, "telegram_token": "123:abc", "telegram_chat_id": "42"})
    await hass.async_block_till_done()
    aioclient_mock.post("https://api.telegram.org/bot123:abc/sendMessage", json={"ok": True})
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/services/request", "service": "cctv", "name": "CCTV", "panel": "Living"})
    msg = await ws.receive_json()
    assert msg["success"] and "cctv" in msg["result"]["requested"]
    assert aioclient_mock.call_count == 1
    sent = aioclient_mock.mock_calls[0][2]
    assert sent["chat_id"] == "42" and "Service: CCTV" in sent["text"] and "From: Living" in sent["text"]

    # the same service again the same day: no second message
    await ws.send_json({"id": 4, "type": f"{DOMAIN}/services/request", "service": "cctv", "name": "CCTV"})
    msg = await ws.receive_json()
    assert msg["success"] and msg["result"]["again"] is True
    assert aioclient_mock.call_count == 1


async def test_panel_automations(hass, hass_ws_client):
    """1.9.0: WHEN / IF / THEN from the panel → automations.yaml; only devices labelled Automation; pause; read-only after a change in HA."""
    with open(hass.config.path("configuration.yaml"), "w") as f:
        f.write("scene: !include scenes.yaml\nautomation: !include automations.yaml\n")
    with open(hass.config.path("scenes.yaml"), "w") as f:
        f.write("[]\n")
    with open(hass.config.path("automations.yaml"), "w") as f:
        f.write("- id: mine\n  alias: Installer\n  triggers: []\n  actions: []\n")
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "scene", {})
    assert await async_setup_component(hass, "automation", {"automation": []})
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={"timer_actions": True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    reg = er.async_get(hass)
    win = reg.async_get_or_create("binary_sensor", "test", "win", suggested_object_id="window")
    ac = reg.async_get_or_create("climate", "test", "ac", suggested_object_id="ac")
    lamp = reg.async_get_or_create("light", "test", "lamp", suggested_object_id="lamp")
    reg.async_update_entity(win.entity_id, labels={"automation"})
    reg.async_update_entity(ac.entity_id, labels={"automation"})
    hass.states.async_set(win.entity_id, "off", {"device_class": "window"})
    hass.states.async_set(ac.entity_id, "cool", {"hvac_modes": ["off", "cool", "heat"], "min_temp": 16, "max_temp": 30})
    hass.states.async_set(lamp.entity_id, "off", {})

    ws = await hass_ws_client(hass)
    model = {"name": "AC off · window", "when": [{"kind": "device", "entity": win.entity_id, "state": "on", "for": 2}],
             "if": [{"kind": "days", "days": ["mon", "tue"]}], "then": [{"kind": "device", "entity": ac.entity_id, "do": "off"}]}
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/auto/save", "model": model})
    msg = await ws.receive_json()
    assert msg["success"], msg
    aid = msg["result"]["id"]
    assert aid.startswith("ssv_auto_")
    text = open(hass.config.path("automations.yaml")).read()
    assert "id: mine" in text and aid in text and "climate.turn_off" in text

    # a device without the label Automation is refused
    bad = dict(model, then=[{"kind": "device", "entity": lamp.entity_id, "do": "on"}])
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/auto/save", "model": bad})
    msg = await ws.receive_json()
    assert not msg["success"] and "Automation" in msg["error"]["message"]

    await ws.send_json({"id": 3, "type": f"{DOMAIN}/auto/list"})
    msg = await ws.receive_json()
    items = msg["result"]["items"]
    assert len(items) == 1 and items[0]["id"] == aid and not items[0]["readonly"] and items[0]["model"]["name"] == "AC off · window"
    assert items[0]["entity_id"] and items[0]["on"] is True and msg["result"]["multi"] is False

    await ws.send_json({"id": 4, "type": f"{DOMAIN}/auto/pause", "auto": aid, "on": False})
    assert (await ws.receive_json())["success"]
    assert hass.states.get(items[0]["entity_id"]).state == "off"

    # changed in Home Assistant → read-only on the panel, saving refused
    with open(hass.config.path("automations.yaml")) as f:
        txt = f.read()
    with open(hass.config.path("automations.yaml"), "w") as f:
        f.write(txt.replace("AC off · window", "Edited by hand"))
    await ws.send_json({"id": 5, "type": f"{DOMAIN}/auto/list"})
    assert (await ws.receive_json())["result"]["items"][0]["readonly"] is True
    await ws.send_json({"id": 6, "type": f"{DOMAIN}/auto/save", "auto": aid, "model": model})
    assert not (await ws.receive_json())["success"]

    await ws.send_json({"id": 7, "type": f"{DOMAIN}/auto/delete", "auto": aid})
    assert (await ws.receive_json())["success"]
    text = open(hass.config.path("automations.yaml")).read()
    assert aid not in text and "id: mine" in text
    await ws.send_json({"id": 8, "type": f"{DOMAIN}/auto/delete", "auto": "mine"})
    assert not (await ws.receive_json())["success"]


async def test_automation_build_parts(hass):
    """Every trigger, condition and action kind builds; no disarm / unlock action exists."""
    from custom_components.ssv_dashboard.automations import Bad, build
    await _setup(hass)
    reg = er.async_get(hass)
    for dom, oid, st, at in (("sensor", "temp", "24", {"device_class": "temperature"}), ("cover", "blind", "open", {}), ("light", "cove", "on", {}),
                             ("alarm_control_panel", "ajax", "disarmed", {}), ("weather", "home", "sunny", {}), ("person", "dima", "home", {"device_trackers": ["device_tracker.pixel"]})):
        e = reg.async_get_or_create(dom, "test", oid, suggested_object_id=oid)
        reg.async_update_entity(e.entity_id, labels={"automation"})
        hass.states.async_set(e.entity_id, st, at)
    hass.services.async_register("notify", "mobile_app_pixel", lambda c: None)
    hass.states.async_set("scene.relax", "2026-12-01T10:00:00")
    m = {"name": "All", "when": [
        {"kind": "value", "entity": "sensor.temp", "op": "above", "value": 26, "for": 5},
        {"kind": "scene", "entity": "scene.relax"}, {"kind": "scene", "entity": "away:im_away"},
        {"kind": "alarm", "entity": "alarm_control_panel.ajax", "state": "armed_away"},
        {"kind": "presence", "event": "left"}, {"kind": "forecast", "hours": 3}],
        "if": [{"kind": "time", "after": "08:00", "before": "22:00"}, {"kind": "sun", "when": "night"},
               {"kind": "weather", "cond": "dry"}, {"kind": "presence", "who": "away"}, {"kind": "alarm", "entity": "alarm_control_panel.ajax", "state": "armed"}],
        "then": [{"kind": "device", "entity": "cover.blind", "do": "position", "position": 30}, {"kind": "device", "entity": "light.cove", "do": "on", "brightness": 40},
                 {"kind": "scene", "entity": "scene.relax"}, {"kind": "wait", "minutes": 5}, {"kind": "notify", "message": "Rain soon, windows open"}]}
    cfg = build(hass, "ssv_auto_x", m)
    assert len(cfg["triggers"]) == 6 and len(cfg["conditions"]) == 5
    assert cfg["actions"][0]["action"] == "weather.get_forecasts" and cfg["actions"][-1]["action"] == "notify.mobile_app_pixel"
    assert cfg["triggers"][2] == {"id": "t2", "trigger": "event", "event_type": f"{DOMAIN}_away", "event_data": {"mode": "im_away"}}
    from homeassistant.components.automation.config import async_validate_config_item
    assert await async_setup_component(hass, "automation", {"automation": []})
    ok = await async_validate_config_item(hass, "ssv_auto_x", cfg)
    assert ok is not None and not getattr(ok, "validation_error", None), getattr(ok, "validation_error", None)
    from homeassistant.helpers.template import Template
    tpl = Template(cfg["actions"][1]["value_template"], hass)
    fc = lambda conds: {"weather.home": {"forecast": [{"condition": c} for c in conds]}}  # noqa: E731
    assert tpl.async_render({"trigger": {"id": "forecast"}, "fc": fc(["sunny", "sunny", "rainy", "rainy"])}) is True
    assert tpl.async_render({"trigger": {"id": "forecast"}, "fc": fc(["sunny", "rainy", "rainy", "rainy"])}) is False
    assert tpl.async_render({"trigger": {"id": "t0"}}) in (True, "true")
    cfg = build(hass, "ssv_auto_z", dict(m, when=[{"kind": "time", "at": "07:30"}, {"kind": "sun", "event": "sunset", "offset": -15}]))
    assert cfg["triggers"][1]["offset"] == "-00:15:00" and cfg["actions"][0]["action"] != "weather.get_forecasts"
    with pytest.raises(Bad):
        build(hass, "ssv_auto_y", dict(m, then=[{"kind": "device", "entity": "alarm_control_panel.ajax", "do": "off"}]))
