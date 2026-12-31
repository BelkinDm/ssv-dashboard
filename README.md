# SSV Dashboard

Wall panels, room panels, a phone and a tablet dashboard for Home Assistant — installed and updated from HACS.

Everything on the panels is built from Home Assistant itself: floors → rooms → entities, sorted by **labels**. Nothing is listed by hand, so the same release works on every site.

| Part | What it is |
| --- | --- |
| Wall panel 10″ (`panel.html`) | Home, Rooms with a page per room, Lights, Climate (air conditioning; floor heating as a status line), Heating (heated walls and floor heating), Curtains, Water, Cameras, Intercom, Security — then, under a thin line, Schedule, Scenes, Automations — then Services; Night at the bottom. The menu scrolls when the tabs do not fit; every list that scrolls shows a thin line with a slider on its left. Floor buttons on Climate and Heating show how many devices are on, as on Lights |
| Room panel 4″ (`room.html`) | Light, curtains, climate, WC and water of one room, night mode; the header shows the room's temperature and humidity, on the WC tab the WC's own (sensors labelled Temperature Humidity in the WC) |
| Phone (`phone.html`) | Same logic with bottom tabs Home · Rooms · Lights · Climate · More; on a screen of 600 × 900 or more it switches to the Tablet dashboard, if this Home Assistant has one. **More → Intercom**: live video of the Doorbell camera, Answer / Reject / Hang up, doors with a confirmation. A camera opens full screen; with the phone turned sideways it fills the whole screen (turning on Intercom, or on Cameras with one camera, opens it by itself; rotation must be allowed in the phone) |
| RGB / RGBW lights | Tile like a dimmable light, in the light's own colour, with the colour name under it. Hold it: colour circle, BRIGHT, WHITE (RGBW only), 8 colours and **Color cycle** — the light goes round the 8 colours, a new one every 2.5 s with a 2 s transition; every light in the cycle shows the same colour at the same time. A picked colour, Off or tapping Color cycle again ends it. Labels RGB / RGBW, or found by the colour modes the light reports (the RGB label hides the White slider) |
| I'm away / Long Term away | House scenes of the 10″ panels (not on 4″, tablet or phone). **I'm away** turns off everything labelled **Away**. **Long Term away** turns off the same, then while it is on: every evening switches lights on now and then (default from sunset to 23:00, 2–4 times, 5–20 min, 10–30 %) — lights labelled **Long Term**, none labelled: the Cove lights; once a week runs the air conditioners in Dry mode (default Sunday 13:00 for 1 h) — climates labelled Long Term with a Dry mode, none labelled: every AC. Tapping it again ends it. On the Scenes tab → Manage the owners change the settings, take a scene off Home, delete it or add it back |
| User scenes | Made on the **Scenes** tab (no longer from Home); in **Manage** every user scene of the house is listed, also those shown only on other panels, with where each is shown — so any of them can be changed or deleted from the 10″ panel. The owner and users create, change and delete their own scenes from devices labelled **Scene Device** — only with values the device supports; brightness, colour, AC mode, set point and fan speed; each device can start later and go back after N minutes; check boxes choose the panels and the 10″ Home page |
| Schedules | Schedule tab (10″, tablet, phone): device, days and On / Off times. All choices open in panel-style windows, never the white Android lists: **Device** — rooms on the left, devices with a coloured icon on the right (light — amber bulb, boiler — red drop, pump — green, AC — blue snowflake, floor / wall heating — red, curtains — violet, watering — teal); **Action** — On / Off, Open / Close, Heat or Cool / Off (climate rows with Heat / Cool also have a set point); **Time** — 24 h, two fields hours : minutes and a number pad that only lets you type 00–23 and 00–59; Sunrise / Sunset with a shift. Windows open and close softly |
| Floor-heating thermostat | **Make thermostat** on the SSV page: Generic Thermostat on the relay + room sensor, named `UFH <Room>` (panels, scenes and schedules show just UFH; older `<Room> floor heating` names are changed once in 1.6.5 unless typed by hand), set point 16–35 °C, step 1 °C, 5 min between valve switchings. It heats up to the set point, then waits (Standby) until the room is 2 °C under it (cold tolerance 2, hot tolerance 0); switched on or set higher while the room is under the set point, it opens the valve at once. Panels show three states: Heating (valve open), Standby, Off. Thermostats SSV made earlier get the step and hysteresis (1.6.1) and the 16–35 °C range and hysteresis 2 / 0 (1.6.4) once at the first start of that version |
| Run timers | Run buttons (e.g. 1h / 2h / 3h) for heated walls, hot water and recirculation (floor heating: On / Off, set point and schedules, no Run) — chosen on the SSV Dashboard page; the integration turns the device off when the timer ends |
| Panel clocks | Follow Home Assistant's time and time zone, not the tablet's clock (no `sensor.ssv_time` since 1.7.0 — it wrote to the database every minute; its entry is removed at start) |
| Services tab | Client ID and subscription (test cards), then what can be added: Voice control, Energy monitoring, Curtains and blinds, CCTV, Video intercom and access, Water leak protection, Door and window sensors, Alarm system, Multi-room audio, Car integration, Maintenance and support plan — each with a line of description, **Demo** (a window with the description, where it shows up and a preview with demo data) and **Request** (a Telegram message to the installer: object, client ID, service, panel, time; once a day per service, then the button shows *Requested* with the date). Installed systems show *Installed*. The Telegram bot token and chat ID are set in the integration options (Settings → Devices & services → SSV Dashboard → Configure) |
| Automations tab | 10″, tablet and phone (not 4″). Cards like Schedule: icon of the main action, name, rooms · days, a pause switch, then WHEN / IF / THEN lines (or / and between them, up to 3 per block, then *N more*), last run or *Paused*, Edit. The editor: **When** (any of) — devices (open, closed, on, off, motion, water), temperature / humidity above or below (for N min), time, sunrise / sunset with a shift, a scene runs (also I'm away, Long Term away), alarm armed / disarmed / goes off, presence, weather now (rain, storm, temperature, wind) and forecast (rain expected in N h); **If** (all of) — time window, days, day or night, device state, temperature, alarm, presence, weather; **Then** (in order) — run a scene, lights, switches, climate, curtains, Notify to the phone, wait. Only devices labelled **Automation** are offered (ticked on the SSV page → Automation); disarm and unlock are never offered. The automation is a normal Home Assistant automation in `automations.yaml` with the id `ssv_auto_…`; changed in Home Assistant, it shows read-only on the panel (pause only). Phones: one shared account (Notify to the phone of the home, presence = that phone) or one account per person (Notify to everyone or chosen people; everyone left, someone came, a person came or left) — chosen when the integration is added, changed in its options |
| Scene cards | Under the name: the rooms of the scene (*Whole home* for I'm away / Long Term away and scenes without a room) and what the scene touches as icons with counts (lights, AC, curtains…). The small **i** opens the description and every device with what it does; Run is there too. Scenes tab: the total counts every scene; no room filter (each card says its rooms) |
| Panels | Each screen is a panel with a name, screen type (10″, 4″, Tablet, Phone; 5.5″ Main / Room coming), purpose (residential, hotel room, office, gym, common area), rooms, attached rooms (WC, Shower…) and tabs; each gets its own dashboard and labels `Panel <Name>`, `Panel <Name> <Room>` |
| SSV Dashboard page | Admin page in the sidebar: panels, start page, scene places and order per panel, tablet start files, run times, and a check of the integrations each tab needs with install through HACS |
| Screen care | Panels dim the screen backlight to 20 % after the same idle time as the return to Home, through Fully Kiosk (first touch only wakes); a panel never stays on “404: Not Found” or “Bad Gateway” while Home Assistant starts |

## Install

1. HACS → ⋮ → **Custom repositories** → `https://github.com/BelkinDm/ssv-dashboard`, type **Integration**.
2. Find **SSV Dashboard** → **Download** → restart Home Assistant.
3. **Settings → Devices & services → Add integration → SSV Dashboard**.
4. Open **SSV Dashboard** in the sidebar:
   - **Integrations** shows what every tab needs; missing ones from HACS (Scheduler, WebRTC Camera, kiosk-mode, card-mod) install with one button, then restart and press **Add**;
   - **New panel** — name, screen, purpose, rooms, attached rooms (room panel), tabs, night screen; saving creates the dashboard `/ssv-<id>/main` and the labels `Panel <Name>` / `Panel <Name> <Room>`;
   - **Start page** makes a dashboard the start page for everyone;
   - **Tablet file** downloads the start file of a panel for its tablet (see [Tablets](#tablets-fully-kiosk));
   - in the panel editor, **Scenes** sets how many scene places Home (10″) or the button row (4″) has and the order of the scenes;
   - **Floor heating on relays** — relays / valves with the label UFH; where the room has a temperature sensor (label Temperature Humidity), **Make thermostat** creates Home Assistant's Generic Thermostat (relay + sensor): the panels show the room temperature and the set point; without a sensor the panels show On / Off and Run;
   - **Run timers** — tick heated walls, hot water, recirculation, type the buttons in minutes, press Save;
   - when a new SSV Dashboard is out, the page shows **Update now** and Home Assistant shows a notification (push to a phone: integration options → notify service).
5. For the **Automations** tab: `automation: !include automations.yaml` in configuration.yaml (Home Assistant has it by default); tick the devices on the SSV page → **Automation**.
6. For **Services → Request**: integration options → *Telegram bot token* and *Telegram chat ID* (who gets the requests). Without them Request says “Couldn't send. Try again later”.

Then put labels on your entities (Settings → Entities → select → Add label). The labels are created by the integration, all named in one style: every word capitalised, spaces between words, abbreviations in capitals (AC, UFH, CCTV, WC). The full list is at the [bottom of this page](#labels); the SSV Dashboard page shows the same list live, with the labels of every panel and where each label is used.

## Tablets (Fully Kiosk)

When the power comes back, a tablet starts faster than Home Assistant. Without help it shows “Unable to connect”, “Bad Gateway” or a white “404: Not Found” and stays there. SSV Dashboard avoids this in two places:

1. **Inside Home Assistant** the dashboards open the panel through `/local/ssv/loader.html` (the integration writes it to `/config/www/ssv/`). Home Assistant serves it even while it is still starting; it shows “Reconnecting…” and opens the panel as soon as SSV Dashboard answers. The loader stays as a guard around the panel: every 15 s it checks that the panel is still there, and if after an update or a restart the panel was left on “404: Not Found”, “Bad Gateway” or a blank screen, it shows “Reconnecting…” · “Your home automation will start soon” and opens the panel again as soon as SSV Dashboard answers — no reload by hand, no Fully Kiosk timer. On a new install `/local` works after one more restart; the SSV Dashboard page then switches the dashboards over by itself.
2. **On the tablet** keep the panel's start file: SSV Dashboard page → panel → **Tablet file** → `ssv-start-<id>.html`. Copy it to the tablet's *Download* folder.

Fully Kiosk Browser settings (menu names can differ a little between Fully versions):

| Setting | Value |
| --- | --- |
| Web Content Settings → Start URL | `file:///sdcard/Download/ssv-start-<id>.html` |
| Web Content Settings → Enable File Access / Allow local files | on |
| Web Auto Reload → Reload on Network Reconnect | on |
| Advanced Web Settings → Enable JavaScript Interface | on — the panel dims the screen backlight to 20 % when idle; without it the screen is not dimmed |
| Device Management → Keep Screen On | on |

The start file shows the time and “Reconnecting…”, checks Home Assistant every few seconds (`/ssv_dashboard/ping.png`) and opens the panel's dashboard only when SSV Dashboard answers. An open panel keeps its last view while the connection is lost and reconnects by itself.

## Panel address parameters

| Parameter | Meaning |
| --- | --- |
| `panel=` | Panel id — everything else comes from the panel's settings on the SSV Dashboard page |
| `room=`, `villa=`, `place=` | Older addresses only: still honoured and win over the stored settings |
| `tablet=` | Phone only: where large screens are sent (default `/ssv-tablet/main`); without that dashboard the phone layout stays |
| `stay=1` | Phone only: never switch to Tablet |
| `diag=1` | Installer view: also show unavailable entities |

## Updates

Publish a GitHub release with a higher `version` in `manifest.json`. HACS shows the update; after **Update** and a restart, every open panel reloads itself within 10 minutes. Rooms, labels, users, user scenes and settings are not touched by an update.

## Moving from the old `/local/morea` files

On the SSV Dashboard page, dashboards that still use `/local/morea/…` show **Move to SSV files**. After moving all of them, the old `inex_scenes` integration and the two “INEX Panel – … timer finished” automations can be removed: scenes made with it keep working, and the timers are handled by SSV Dashboard.

Since 1.5 nothing SSV makes carries the old INEX name: at start SSV replaces timer helpers `timer.inex_…` with `timer.ssv_…` (same duration and labels; a timer that is running is replaced after it ends) and gives old user scenes the id `ssv_user_…` (the scene keeps its name and labels). Night switches are `input_boolean.ssv_night_<room>` (the old `inex_night_` still works). Schedules made on the panels get the tag `ssv`.

---

## По-русски кратко

1. HACS → ⋮ → Custom repositories → `https://github.com/BelkinDm/ssv-dashboard`, тип Integration → Download → перезапуск HA.
2. Настройки → Устройства и службы → Добавить интеграцию → **SSV Dashboard**.
3. В боковом меню **SSV Dashboard**:
   - **Integrations** — чего не хватает вкладкам; недостающее из HACS ставится кнопкой, дальше перезапуск и **Add**;
   - **New panel** — название, экран, назначение, комнаты, привязанные помещения, вкладки, ночной экран. При сохранении создаются дашборд `/ssv-<id>/main` и метки `Panel <Имя>`, `Panel <Имя> <Помещение>`; у комнатной панели всегда есть `Panel <Имя> WC`;
   - **Floor heating on relays** — тёплый пол на реле или клапане (метка UFH). Есть датчик температуры в комнате — кнопка **Make thermostat** создаёт термостат HA (реле + датчик): на панели температура и уставка. Датчика нет — на панели только Вкл / Выкл и Run;
   - **Run timers** — отметить тёплые стены, бойлер, рециркуляцию (у тёплых полов таймеров нет: Вкл / Выкл, уставка, расписания), задать кнопки в минутах, Save;
   - **Labels** внизу страницы — все метки SSV, включая метки панелей, и где они уже стоят. Метки окрашены по группам: свет — жёлтые, климат — оранжевые, шторы — фиолетовые, сцены — зелёные, вода — синие, безопасность — красные, панели — бирюзовые, комнаты — серые; цвет, заданный вручную, не меняется;
   - **Tablet file** у панели — стартовый файл для планшета: положить в папку Download и указать в Fully Kiosk как Start URL (`file:///sdcard/Download/ssv-start-<id>.html`). Планшет ждёт HA и не зависает на «Bad Gateway» / «404».
4. **I'm away** выключает всё с меткой Away. **Long Term away** — то же, плюс вечером случайно ненадолго включает свет с меткой Long Term (нет меток — Cove-подсветку) на 10–30 % и раз в неделю включает кондиционеры на осушение; повторное нажатие выключает. Обе сцены только на 10″, владелец меняет настройки, удаляет или убирает с главной во вкладке Scenes → Manage.
5. Режим тёплого пола: метка On Off Only — только ⏻, метка Thermostat — ⏻ и уставка, без меток — по устройству.
6. Пользовательские сцены делают сами жильцы на панели (вкладка Scenes): яркость, цвет, режим и уставка кондиционера, скорость вентилятора; у каждого устройства своя задержка включения и возврат через N минут; галочками — на каких панелях и на главной 10″.
7. Повесить метки на зоны, устройства и сущности — сами метки создаёт интеграция.
9. Вкладка **Automations** (10″, планшет, телефон): жильцы сами делают автоматизации WHEN / IF / THEN из устройств с меткой Automation (галочки на странице SSV → Automation). Пауза — переключателем на карточке. Телефоны: один общий аккаунт или по аккаунту на человека — выбирается при добавлении интеграции, меняется в её настройках.
8. Вкладка **Services**: у каждого сервиса описание, **Demo** (как это выглядит, демо-данные) и **Request** — сообщение установщику в Telegram (объект, ID клиента, сервис, панель, время; не чаще раза в сутки на сервис). Токен бота и chat ID — в настройках интеграции (Настройки → Устройства и службы → SSV Dashboard → Настроить).

Обновление: новый Release на GitHub → HACS → Обновить → перезапуск. Панели перезагрузятся сами в течение 10 минут; о новой версии SSV сообщает уведомлением в HA. Если после обновления или перезапуска панель осталась на «404: Not Found», «Bad Gateway» или пустом экране, загрузчик это заметит (проверка каждые 15 с), покажет «Reconnecting…» и сам откроет панель, как только SSV ответит.

## Labels

Every label SSV Dashboard reads. Panels look for the **id**; Settings → Labels shows the **name**. Labels are created by the integration — never type an id by hand.

Colours by group, so the list reads at a glance (a colour you set by hand is kept):

| Colour | Labels |
| --- | --- |
| Yellow | Light, On Off Only, RGB, RGBW |
| Orange | Climate, AC, UFH, Thermostat, Heated Wall, Temperature Humidity |
| Purple | Curtain, Net, Blackout, Roller, Shutter, Left, Right, Both Sides |
| Green | Scene, Scene Device, User Scene, Away, Long Term |
| Blue | Water, Hot Water, Recirculation, Valve, Water Meter |
| Indigo | Schedule |
| Red | CCTV, Alarm, Critical, Doorbell |
| Brown | Home, No Panel |
| Teal | Panel &lt;Name&gt;, Panel &lt;Name&gt; &lt;Room&gt; |
| Grey | room labels (Bedroom 1, Kitchen …) |

| Label | Id | What for |
| --- | --- | --- |
| Light | `light` | Lights shown on the panels (also a switch that drives a light) |
| RGB | `rgb` | Colour light: tile in its colour, hold for the colour window and Color cycle (no White slider) |
| RGBW | `rgbw` | Colour light with a white channel: as RGB, plus the White slider |
| On Off Only | `on_off_only` | Dimmable light shown as a plain On / Off switch; on floor heating (UFH) — only ⏻, no set point |
| Climate | `climate` | Climate tab: room thermostats |
| AC | `ac` | Air conditioners (with fan speed buttons on room panels) |
| UFH | `ufh` | Floor heating: a climate, or a relay / valve (switch) — On / Off and its schedules (no Run buttons); with a room sensor the SSV page makes a thermostat of it |
| Thermostat | `thermostat` | Floor heating (UFH) shown as a thermostat: ⏻, set point, Heating / Standby (the default for a climate; wins over On Off Only) |
| Heated Wall | `heated_wall` | Heated walls; can get Run buttons |
| Temperature Humidity | `t_h` | Temperature / humidity sensors for the room header |
| Curtain | `curtain` | Curtains |
| Net | `net` | Curtain look: sheer |
| Blackout | `blackout` | Curtain look: blackout |
| Roller | `roller` | Roller blinds |
| Shutter | `shutter` | Shutters |
| Left | `left` | Curtain opens to the left |
| Right | `right` | Curtain opens to the right |
| Both Sides | `both_side` | Curtain opens to both sides |
| Scene | `scene` | Ready scenes (script.* shown as a scene) |
| Scene Device | `scene_device` | Devices people may use in their own user scenes |
| User Scene | `user_scene` | Put by SSV on user scenes (made on the panels) |
| Away | `away` | Turned off by I'm away and Long Term away (10″ panels) |
| Long Term | `long_term` | Used by Long Term away: lights switched on now and then in the evening, AC drying once a week |
| Home | `home` | Light or tile picked for the Home page; on a scene — one of the scene buttons on Home of the 10″ panels (set by the Home check box in the scene editor) |
| Water | `water` | Water tab (together with a function label) |
| Hot Water | `hot_water` | Water function: hot water / boiler; can get Run buttons |
| Recirculation | `recirculation` | Water function: recirculation; can get Run buttons |
| Valve | `valve` | Water function: main valves |
| Water Meter | `water_meter` | Water function: meters |
| Schedule | `schedule` | Devices offered on the Schedule tab |
| CCTV | `cctv` | Cameras on the Cameras tab |
| Alarm | `alarm` | Alarm panel on the Security tab |
| Critical | `critical` | Leak / smoke / gas sensors: alert on every panel |
| Doorbell | `doorbell` | Intercom device (and its camera); add CCTV to the camera to show it on Cameras too. Live video uses WebRTC Camera when it is installed, otherwise the camera's own stream |
| No Panel | `no_panel` | Never shown on any panel |

Made with each panel on the SSV Dashboard page (the live list with every panel's labels is at the bottom of that page):

| Label | Id | What for |
| --- | --- | --- |
| Panel &lt;Name&gt; | `panel_<id>` | On an area: the whole room goes to that panel. On a device or entity: just that device, wherever it is installed. On a scene: the scene is shown on that panel (a scene without any Panel label is on every panel) |
| Panel &lt;Name&gt; WC | `panel_<id>_wc` | WC tab of a room panel — every room panel has it |
| Panel &lt;Name&gt; &lt;Room&gt; | `panel_<id>_<room>` | Tab of another attached room (Shower, Balcony…) |
| &lt;Room&gt; (e.g. Bedroom 1) | area id (`bedroom_1`) | Room label for each area of a panel: puts a device in that room on the panels (Home, Climate…) |

Example: panel **Bedroom 3** → Panel Bedroom 3 (`panel_bedroom_3`), Panel Bedroom 3 WC (`panel_bedroom_3_wc`), Panel Bedroom 3 Shower (`panel_bedroom_3_shower`).
