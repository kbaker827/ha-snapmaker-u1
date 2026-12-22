<p align="center"><img src="brand/icon@2x.png" alt="Snapmaker U1 3D printer" width="160"></p>

# ha-snapmaker-u1

> A Home Assistant custom integration for the **Snapmaker U1** 3D printer,
> inspired by [ha-bambulab](https://github.com/greghesp/ha-bambulab).
> Live status, temperatures, loaded filament colours, camera, print controls,
> official Top Cover, BIQU Panda Breath / DragonBreath (including filament
> drying), PopStatus and PopKnomi support, and a built-in dashboard card.
> No cloud needed.

![Snapmaker U1 dashboard card: printing (light and dark), paused and idle](docs/images/card-overview.png)

<sub>Mockups of the bundled dashboard card rendered with sample data. Your card
shows your printer's real camera and values.</sub>

## Contents

- [What's new](#whats-new)
- [How it works](#how-it-works)
- [Features](#features)
- [Dashboard card](#dashboard-card)
- [Filament type and colour](#filament-type-and-colour)
- [Panda Breath / DragonBreath chamber heater](#panda-breath--dragonbreath-chamber-heater)
- [Print history and maintenance](#print-history-and-maintenance)
- [Firmware updates](#firmware-updates)
- [Snapmaker firmware features](#snapmaker-firmware-features)
- [Official Top Cover](#official-top-cover)
- [BIQU PopStatus light bar](#biqu-popstatus-light-bar)
- [BIQU PopKnomi status display](#biqu-popknomi-status-display)
- [Extended Firmware extras](#extended-firmware-extras)
- [Installation](#installation)
- [Configuration](#configuration)
- [Authentication](#authentication)
- [Automations](#automations)
- [Troubleshooting](#troubleshooting)
- [Technical notes](#technical-notes)
- [Development](#development)

---

## What's new

The latest releases in brief. Each heading links to the full release notes,
and [all releases](https://github.com/kbaker827/ha-snapmaker-u1/releases) are
on GitHub.

### [1.31.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.31.0)

- New **List print history** service returns the printer's recent print jobs,
  newest first: how each ended, when it ran, how long it took, the filament it
  used and whether the file is still on the printer
  ([example](#list-print-history)).

### [1.30.2](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.30.2) to [1.30.4](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.30.4)

- **Free Storage** updates after a file is uploaded, deleted or moved. It used
  to wait for the next print to finish.
- A printer discovered without its serial number in the announcement is asked
  for it before it is added, so a printer already set up by hostname isn't
  added a second time.
- Errors inside the integration (a printer message it can't read, an entity
  update that fails) are logged as warnings with details the first time,
  instead of only in debug logs, so values that stop updating can be
  reported.
- Reloading the integration no longer leaves the firmware check retrying in
  the background.

### [1.30.1](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.30.1)

- Diagnostics include the connection's reconnect count and last error, the
  Moonraker components and the printer's Klipper objects; camera URL
  credentials and PopStatus/PopKnomi details are redacted.
- The **Print Preview** image no longer asks the printer again on every
  dashboard load when a file has no thumbnail or the download failed.
- Many more tests (WebSocket loop, file-list changes, PopStatus/PopKnomi,
  dashboard card, options).

### [1.30.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.30.0)

- New **List files** service returns the printer's G-code files, to feed
  Start print, Move or rename file and Delete file.
- Services take a **Printer** device picker that only lists U1 printers (the
  old config entry picker also offered PopStatus and PopKnomi entries).
  `config_entry_id` keeps working.
- **Set nozzle temperature** refuses a nozzle the printer doesn't have.
- Error messages from services and controls can now be translated.

### [1.29.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.29.0)

- **Needs Home Assistant 2026.11.2 or later**, the version the tests run
  against. The old 2024.1 minimum was never tested.
- Printers are recognised by their **serial number** instead of their address:
  the same printer can't be added twice (by hostname and by IP), and a
  dismissed discovery stays dismissed when the printer's IP changes. Existing
  entries are migrated, and reconfiguring onto a different printer is refused.
- A printer with an API key that shows up at a new IP address now raises a
  **repair** you can confirm to move it, instead of only a log line.
- The manifest names a code owner, the integration type and its logger.

### [1.28.2](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.28.2)

- Filament runout sensors are named like every other entity (translated, with
  the printer's name in front, e.g. *Snapmaker U1 E0 Filament*). Existing
  entity IDs and history are kept: their unique IDs are migrated in place.
- An entity whose value can't be read now logs a warning with the error
  (once per entity) instead of silently showing unknown.

### [1.28.1](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.28.1)

- **Pause at Layer** no longer fails silently: when the printer doesn't accept
  the pause, a repair issue appears, the new `snapmaker_u1_pause_at_layer_failed`
  event (and **Pause at layer failed** device trigger) fires, and the number
  keeps its layer instead of going back to 0 as if it had paused.
- The integration uses Home Assistant's shared HTTP session instead of opening
  its own for every printer and every connection check.

### [1.28.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.28.0)

- New **Preheat** button and service: heats the bed and every nozzle with
  filament in it, to temperatures from each spool's RFID tag or its material.
- New **All Axes Homed** binary sensor.
- New **Bed Mesh Profile** select to load a saved mesh.
- New **Restart Moonraker** button and **Move or rename file** service.

### [1.27.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.27.0)

- New **Pause at Layer** number: the print pauses when it reaches that layer
  (for a colour swap or an insert), then the number goes back to 0.
- New **Save timelapse** service copies a timelapse video to Home Assistant's
  media folder, so it outlives the printer's small storage.
- New **Delete file** service removes a G-code file from the printer.

### [1.26.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.26.0)

Three features borrowed from the
[Bambu Lab integration](https://github.com/greghesp/ha-bambulab):

- New **Move axis** service to jog the toolhead or bed, and **Extrude or
  retract filament** service for the active tool. Both are refused while a
  print is running or paused.
- New **Print Snapshot** image: a camera still retaken every few seconds or
  minutes while printing, set with the **Print Snapshot Interval** number
  (0, the default, is off).

### [1.25.1](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.25.1)

- With debug logging on, a half-written stock firmware camera frame is logged
  by its size, not as the whole image (about 100 KB per line before).

### [1.25.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.25.0)

- New **Online** binary sensor that stays available when the printer is off,
  for automations on the printer going offline or coming back.
- **Restart Klipper** is available again after Klipper shuts down mid-print
  (1.24.0 kept it off then).
- A pasted address like `http://192.168.1.42/` or `u1.local:7125` works when
  adding or reconfiguring a printer.
- **Print Preview** reloads when the same file name is printed again.
- Diagnostics include the options and the full printer state, with the serial
  number redacted.

### [1.24.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.24.0)

- **Home** and **Restart Klipper** buttons are unavailable during a print, so
  a stray press can't ruin it. Restart Klipper still works after an error.
- Print events carry the print's duration, filament used and weight,
  progress and, for a failed print, the error message.
- The services exist even when the printer was off at startup, and
  `start_print` refuses while a print is running.
- **Bed Target** is unavailable while Klipper isn't ready, like the other
  setpoints.

### [1.23.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.23.0)

- New sensors: **Filament Weight**, **Filament Remaining** and **Print Start
  Time**.
- **Total Filament** and **Estimated Print Time** no longer drop to
  unavailable after a reconnect, during the HTTP fallback poll or when a print
  ends.
- **Refresh interval** no longer drops updates: the latest values are sent
  when the interval ends, and print state changes are sent at once.
- **Print ETA** no longer carries over from the previous print.
- Following a printer to a new address works on port 443, and IPv6 addresses
  give valid URLs.

### [1.22.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.22.0)

- **Time Remaining** and **Print ETA** use the slicer's estimate from the
  file, like the printer's screen. Thanks to @sillyfrog.
- New **Total Filament** and **Estimated Print Time** sensors.
- Optional **Refresh interval** to limit how often live updates reach Home
  Assistant.

### [1.21.1](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.21.1) and [1.21.2](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.21.2)

- On stock firmware, the camera runs at about 5 frames a second, and
  snapshots come back at once. Thanks to @MrJosu.
- The stock firmware camera no longer freezes on a half-written frame.
  Thanks to @nfischer.

### [1.21.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.21.0)

- New **Display Message**, **Idle State**, **Bed Mesh Range**, **CPU Usage**,
  **Memory Usage** and **Cloud Download** sensors.
- **Timelapse Recording** binary sensor and a **Tangle Detection Factor**
  setting for each toolhead.

### [1.20.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.20.0)

- Snapmaker firmware features: print error, activity, toolhead and feeder
  sensors, power-loss resume, print preference and AI detection switches,
  spool details from RFID tags, cavity fan control and a reboot button.
  See [Snapmaker firmware features](#snapmaker-firmware-features).

### [1.19.0](https://github.com/kbaker827/ha-snapmaker-u1/releases/tag/v1.19.0)

- Firmware update entity, print history sensors, discovery, maintenance
  counters and first layer triggers.
- Entities keep their IDs when the printer's IP address changes.

---

## How it works

The Snapmaker U1 runs a modified **Klipper** firmware with a modified **Moonraker**
API server. This integration connects directly to that API over your local network
using:

- **WebSocket** (JSON-RPC 2.0) at `ws://<printer-ip>/websocket` for real-time
  push updates (no polling delay).
- **HTTP REST** at `http://<printer-ip>/` as a fallback and for sending commands.

No Snapmaker account or cloud connection is required. The integration does
**not** include its own Moonraker; it talks to the one running on the printer.

---

## Features

### Sensors
| Entity | Description |
|---|---|
| Print State | `standby` / `printing` / `paused` / `complete` / `error` / `cancelled`. Pick these directly in the automation editor ([example](#automations)) |
| Print Progress | Percentage complete |
| Current Layer / Total Layers | Layer counter for the current print |
| Print Duration | Active printing time (excludes pauses; updated every 10 s) |
| Total Duration | Time since the print started (includes pauses; updated every 10 s) |
| Time Remaining | Estimated time left (updated every 10 s). Uses the slicer's estimate and filament used so far when the file has them, otherwise elapsed time and progress |
| Print ETA | Estimated finish time (timestamp). Moves only when the estimate shifts by more than 5 min (over 1 h left), 1 min (over 10 min left) or 30 s |
| Filament Used | Millimetres of filament consumed |
| Total Filament | Millimetres of filament the slicer expects the print to use (from the file) |
| Estimated Print Time | Print time the slicer estimated for the file |
| Filament Weight | Grams of filament the slicer expects the print to use (from the file) |
| Filament Remaining | Millimetres of filament still to go in the current print (Total Filament minus Filament Used) |
| Print Start Time | When the current print started (timestamp) |
| Filename | Name of the file being printed |
| Bed Temperature / Bed Target | Heated-bed current and target temperature |
| T0–T3 Nozzle Temperature / Target | Per-nozzle current and target temperature (auto-detects up to 4) |
| T0–T3 Filament | Loaded filament, e.g. `PLA Basic`, or `Empty`. Colour, vendor and more as attributes ([details](#filament-type-and-colour)) |
| Chamber / extra temperature sensors | Every Klipper `temperature_sensor` (e.g. chamber, MCU) |
| Panda Breath Temperature | Chamber heater temperature, if present ([details](#panda-breath--dragonbreath-chamber-heater)) |
| Panda Breath Drying Time Left / DragonBreath Heater Element, Blower, Firmware | Chamber heater device state, if present ([details](#panda-breath--dragonbreath-chamber-heater)) |
| Top Cover Filter Used / Filter Life / Circulation Fan RPM | Filter hours used, % life left and fan speed, if the official Top Cover is fitted ([details](#official-top-cover)) |
| Part Cooling Fan | Fan speed in % |
| Print Speed / Flow Rate | Current speed and flow overrides in % |
| Klipper State | `ready` / `startup` / `shutdown` / `error` |
| Display Message | The text on the printer's screen set with `M117` (*unknown* while there is none) |
| Idle State | Klipper's idle timeout: `Idle` / `Printing` / `Ready` (diagnostic) |
| Bed Mesh Range | Highest minus lowest point of the active bed mesh, in mm, with the `profile` and number of `points` (diagnostic) |
| Print Error / Activity | The printer's error message and what it's doing (e.g. `bed_leveling`, `auto_load`) ([details](#snapmaker-firmware-features)) |
| T0–T3 Nozzle Diameter / Tool Changes / Feeder | Fitted nozzle size, the printer's own tool-change counter and the filament feeder state ([details](#snapmaker-firmware-features)) |
| CPU Temperature / CPU Usage / Memory Usage / Free Storage / Last Job | The printer's computer and its print history ([details](#snapmaker-firmware-features)) |
| Cloud Download | A file the printer is downloading from the Snapmaker app or cloud ([details](#snapmaker-firmware-features)) |
| Current Object / Last Timelapse | Object being printed and the newest timelapse video, if available ([details](#extended-firmware-extras)) |
| Total Prints / Total Print Time / Total Filament Used / Longest Print | Lifetime totals from the printer's print history ([details](#print-history-and-maintenance)) |
| T0–T3 Heater Time / T0–T3 Filament Total / T0–T3 Part Fan Run Time / Part Fan Run Time | Usage counters for maintenance reminders, counted by Home Assistant ([details](#print-history-and-maintenance)) |
| Toolhead Position | X/Y/Z coordinates (with individual attributes). **Disabled by default**: it changes with every move, so enable it under the entity's settings if you need it (updated every 10 s) |

### Binary sensors
| Entity | Description |
|---|---|
| Online | On while Home Assistant can reach the printer. Unlike the other entities it stays available when the printer is off, so automations can trigger on it going offline or coming back (diagnostic) |
| Printer Ready | On when Klipper reports `ready` |
| All Axes Homed | On when X, Y and Z are all homed (`homed_axes` attribute lists which are) |
| Printing | On while a print is running |
| Paused | On while a print is paused |
| Error | On when a Klipper/print error is active (message in attributes) |
| Filament runout | One per filament sensor (the U1's `filament_motion_sensor e0…e3`, named *E0 Filament* … *E3 Filament*, and any `filament_switch_sensor`); on when filament is **not** detected |
| Timelapse Recording | On while the printer's own timelapse records ([details](#snapmaker-firmware-features)) |
| T0–T3 Feeder Problem / Interrupted Print | A filament feeder error, and a print a power cut interrupted that can be resumed ([details](#snapmaker-firmware-features)) |
| Panda Breath / DragonBreath Connected, Drying, Fault | Chamber heater link, Panda Breath filament drying and DragonBreath faults ([details](#panda-breath--dragonbreath-chamber-heater)) |
| Printer connection (PopStatus / PopKnomi) | On while a BIQU accessory is connected to the printer ([PopStatus](#biqu-popstatus-light-bar), [PopKnomi](#biqu-popknomi-status-display)) |

### Buttons
| Button | Action |
|---|---|
| Pause Print / Resume Print / Cancel Print | Control the active print |
| Emergency Stop | Immediately halts all motion |
| Home All Axes | `G28` (not during a print) |
| Home X / Y / Z | Home a single axis (not during a print) |
| Restart Klipper | Restarts the Klipper process. Not during a running print, but always available when Klipper isn't ready (an error or shutdown, even one that happened mid-print) |
| Restart Moonraker | Restarts the printer's API server; Home Assistant reconnects by itself (not during a print) |
| Preheat | Heats the bed and every nozzle with filament in it ([details](#preheat)) (not during a print) |
| Reboot Printer | Reboots the printer's computer (not during a print, firmware upgrade, calibration or filament load) |
| Resume Interrupted Print / Rescan T0–T3 Spool | Power-loss recovery and reading a spool's RFID tag again ([details](#snapmaker-firmware-features)) |
| Reset Top Cover Filter | Resets the filter counter after fitting a new filter (Top Cover only) |
| Reset T0–T3 Counters / Reset Part Fan Counter | Starts a part's usage counters again after a replacement ([details](#print-history-and-maintenance)) |
| Panda Breath Start / Stop Drying, DragonBreath Reset Fault | Chamber heater drying and fault reset, if present ([details](#panda-breath--dragonbreath-chamber-heater)) |

### Controls (numbers, selects, switches, lights)
| Entity | Description |
|---|---|
| Bed Target Temperature | Set the bed temperature (0–120 °C) |
| T0–T3 Target Temperature | Set each nozzle temperature (0–300 °C) |
| Part Cooling Fan Speed | 0–100 %, for the active toolhead's fan |
| Cavity Fan | The U1's cavity fan, 0–100 % (`rpm` attribute) |
| T0–T3 Tangle Detection Factor | How much filament slip counts as a tangle, per toolhead ([details](#print-preferences)) |
| Print Speed Override / Flow Rate Override | `M220` / `M221` |
| Panda Breath Target | Chamber heater target; `0` turns it off, otherwise between its min and max (e.g. 15–70 °C) |
| Panda Breath Drying Temperature / Drying Time | Settings for the next filament drying cycle ([details](#filament-drying-panda-breath)) |
| Print File | Pick a file from the printer and start printing it ([details](#starting-a-print)) |
| Active Tool | Switch between T0–T3 (not while a print is running or paused) |
| Bed Mesh Profile | Shows the saved mesh in use and loads another one (`BED_MESH_PROFILE LOAD=`). Not during a print; only when meshes are saved |
| Print preferences / AI detection | Bed levelling, flow calibration, timelapse, auto refill, tangle detection and the camera's AI checks ([details](#snapmaker-firmware-features)) |
| Work Light | The cavity light (reads its real state from the printer) |
| Exclude Object / Active Spool / Timelapse | Skip an object mid-print, the active Spoolman spool, and timelapse recording, if available ([details](#extended-firmware-extras)) |
| DragonBreath Filter | Chamber filter fan, if present |
| Top Cover Mode / Exhaust Fan / Circulation Fan | Official Top Cover purifier mode and fans, if fitted ([details](#official-top-cover)) |
| PopStatus Light / Light mode | BIQU PopStatus light bar on/off, brightness and Simple/Advanced mode ([details](#biqu-popstatus-light-bar)) |
| PopKnomi Print progress display / Error display / Screen off | BIQU PopKnomi screen settings ([details](#biqu-popknomi-status-display)) |

### Starting a print
The **Print File** select lists the G-code files on the printer, newest
first. New uploads appear automatically. **Choosing a file starts printing
it immediately**, so double-check the file and that the bed is clear.

It's a dropdown, so on a dashboard use the tile card's *Select options*
feature (not *Toggle*), or an entities card:

```yaml
type: tile
entity: select.<printer>_print_file
features:
  - type: select-options
```

While a print is running or paused, choosing a file shows an error instead
of starting a second print. The entity is unavailable while the printer
isn't ready or has no files. You can also start a print from an automation
with `snapmaker_u1.start_print`.

### Camera
- **Webcam**: camera URLs are discovered from Moonraker (`/server/webcams/list`),
  falling back to `/webcam/snapshot.jpg` and `/webcam/stream.mjpg`.
- **Every camera** the printer lists gets its own camera entity, e.g. a USB
  camera at `/webcam2/` on the Extended Firmware becomes `camera.<printer>_webcam_usb`
  ([details](#extended-firmware-extras)).
- **RTSP**: when the Extended Firmware's RTSP server is on, Home Assistant
  plays (and can record) its H.264 stream instead of the MJPEG proxy.
- If the snapshot endpoint fails, a frame is taken from the MJPEG stream
  instead. That also wakes a stock U1 camera that has gone idle.
- **Stock firmware** without a `/webcam/` stream: the integration wakes the
  camera the way the Snapmaker app does (`camera.start_monitor` over the
  WebSocket) and shows the frame the printer then writes to
  `/server/files/camera/monitor.jpg`, which it rewrites about 5 times a second
  for a few minutes. While the camera is awake a snapshot is returned at once
  and the camera is kept awake; the live view is built from these stills and
  runs at the printer's ~5 frames a second.
- The live view proxies the printer's MJPEG stream directly.
- The URLs in use are shown as `snapshot_url` / `stream_url` attributes on
  the camera entity.

On a Home Assistant **Picture Entity** card, `camera_view` defaults to `auto`,
which only refreshes a snapshot once every 10 seconds. Set `camera_view: live`
(or use the bundled [Snapmaker U1 card](#dashboard-card), which streams live by
default) to get the live ~5 fps feed on stock firmware or the proxied MJPEG /
RTSP stream on Extended Firmware:

```yaml
type: picture-entity
entity: camera.<printer>_webcam
camera_view: live
```

> **Note:** The camera is served by the **printer**, not by Home Assistant.
> Test camera URLs against the printer's IP, e.g.
> `http://<printer-ip>/webcam/snapshot.jpg`, not your Home Assistant address.

### Print preview
- **Print Preview** (`image.<printer>_print_preview`): the thumbnail your
  slicer embedded in the file being printed (or the last one printed), read
  from Moonraker's file metadata. The largest thumbnail in the file is used.
- It changes when a new file is loaded, and has no image while no file is
  loaded or when the file has no thumbnail (enable thumbnails in your slicer).
- Show it on a dashboard with a Picture Entity or Tile card.

### Print snapshot
- **Print Snapshot** (`image.<printer>_print_snapshot`): a still from the
  Webcam, taken when a print starts and then every **Print Snapshot Interval**
  seconds while the print runs or is paused.
- **Print Snapshot Interval** (`number.<printer>_print_snapshot_interval`,
  under Configuration) is 0, off, until you set it. Up to 3600 seconds. It is
  kept across restarts.
- The last still stays after the print ends or when a capture fails, and the
  image's last-updated time says when it was taken. It is unavailable until
  the first still.
- Use it for a print-progress notification without streaming the camera, or
  to see how a print looked when it ended.

### Preheat
The **Preheat** button heats the printer for the filament that is loaded:

- Each nozzle with filament in it goes to the low end of that spool's range:
  from the RFID tag of a Snapmaker spool, otherwise typical values for the
  material picked on the touchscreen (PLA 200 °C, PETG 235 °C, ABS/ASA
  250 °C, TPU 220 °C, PA 260 °C, PC 270 °C; unknown materials use PLA's).
- The bed goes to the warmest any loaded filament wants (PLA 60 °C, PETG
  70 °C, ABS/ASA/PC 100 °C, ...).
- Nozzles without filament stay cold, and no tool change happens.

The `snapmaker_u1.preheat` service does the same, and takes
`nozzle_temperature` and `bed_temperature` to override either. Both are
refused while a print runs or is paused.

### Pause at layer
- **Pause at Layer** (`number.<printer>_pause_at_layer`, under Configuration):
  set a layer number and the print pauses when it reaches that layer. Use it
  to swap filament or drop in a magnet or nut. Resume from the printer or with
  the Resume button.
- It pauses once, then goes back to 0 (off), so resuming doesn't pause again.
  If the printer doesn't accept the pause (it's busy, disconnected, or Klipper
  errored), the print carries on: Home Assistant raises a repair issue, fires
  `snapmaker_u1_pause_at_layer_failed` (also the **Pause at layer failed**
  device trigger) and keeps the layer in the number. Setting the number again
  clears the issue.
  It also goes back to 0 when the print ends before reaching the layer, so it
  never pauses the next print by surprise.
  Set it before the print or during it; a layer the print has already passed
  is refused. It is kept across Home Assistant restarts.
- It needs a slicer that reports layers. The U1 profiles in Snapmaker Orca do;
  the **Current Layer** sensor shows whether yours does.

### Services
| Service | Description |
|---|---|
| `snapmaker_u1.execute_gcode` | Send any G-code command or macro |
| `snapmaker_u1.set_bed_temperature` | Set heated-bed target (°C) |
| `snapmaker_u1.set_nozzle_temperature` | Set a nozzle target (°C) by extruder index, without changing the active tool |
| `snapmaker_u1.start_print` | Start a file that is already on the printer (refused while a print is running or paused) |
| `snapmaker_u1.exclude_object` | Stop printing one labelled object of the running print ([details](#exclude-object)) |
| `snapmaker_u1.move_axis` | Jog X or Y (toolhead) or Z (bed) by a distance in mm; the axis must be homed. Refused during a print |
| `snapmaker_u1.preheat` | Heat the bed and loaded nozzles for their filament, optionally to given temperatures ([details](#preheat)) |
| `snapmaker_u1.move_file` | Move or rename a G-code file on the printer (not the one being printed) |
| `snapmaker_u1.delete_file` | Delete a G-code file from the printer (not the one being printed) |
| `snapmaker_u1.save_timelapse` | Copy a timelapse video (the newest by default) to the media folder, under My media → snapmaker_u1. Returns the saved path |
| `snapmaker_u1.list_files` | List the G-code files on the printer (newest first, with size and last change), to pick a name for `start_print`, `move_file` or `delete_file`. Returns a response ([example](#list-files)) |
| `snapmaker_u1.list_print_history` | List the printer's recent print jobs, newest first, with status, times, durations and filament used. Returns a response ([example](#list-print-history)) |
| `snapmaker_u1.extrude` | Push out (positive length) or pull back (negative) up to 50 mm of filament on the active tool, at 1–20 mm/s. The nozzle must be hot. Refused during a print |

All services take the printer as `device_id`: the **Printer** picker in the
action editor, which only offers Snapmaker U1 printers (not PopStatus or
PopKnomi entries). `config_entry_id` still works, so existing automations and
scripts don't need changing; it's under *Show advanced settings* in the editor.
Give one or the other. A service the printer can't carry out (off, Klipper not
ready, command refused) fails with the printer's reason.
`set_nozzle_temperature` refuses an `extruder_index` the printer doesn't have. The services exist even when no printer has loaded (for example, it
was off when Home Assistant started): a call then fails with a "not loaded"
error instead of "action not found". Commands that take a while, such as homing or a long macro, are given up
to 10 minutes to finish.

#### Service parameters

Every service also takes `device_id` (or `config_entry_id`), as above.

| Service | Parameters |
|---|---|
| `execute_gcode` | `script` (required): G-code, one command per line |
| `set_bed_temperature` | `temperature` (required): 0–120 °C |
| `set_nozzle_temperature` | `temperature` (required): 0–300 °C; `extruder_index`: 0–3 for T0–T3, default 0 |
| `start_print` | `filename` (required): path inside the printer's gcodes folder, as `list_files` returns it |
| `exclude_object` | `name` (required): object name, from the **Current Object** sensor's `objects` attribute |
| `move_axis` | `axis` (required): `X`, `Y` or `Z`; `distance` (required): -300 to 300 mm, not 0 |
| `extrude` | `length` (required): -50 to 50 mm, not 0; `speed`: 1–20 mm/s, default 5 |
| `preheat` | `nozzle_temperature`: 0–300 °C; `bed_temperature`: 0–120 °C. Both optional; without them each spool's own temperature is used |
| `move_file` | `filename` (required): the file to move; `new_filename` (required): its new path |
| `delete_file` | `filename` (required) |
| `save_timelapse` | `filename`: a video in the printer's timelapse folder, default the newest |
| `list_files` | none |
| `list_print_history` | `limit`: how many jobs, 1–100, default 10 |

### Diagnostics
**Settings → Devices & Services → Snapmaker U1 → ⋮ → Download diagnostics**
gives you the integration's options, everything it knows about the printer's
state, camera URLs and Top Cover state, plus:

- **Connection health**: whether the WebSocket is up, how often it dropped and
  reconnected, the last reason and when, and the last error of the fallback
  polling.
- **Moonraker components** loaded on the printer (Spoolman, timelapse, …).
- **Klipper objects**: every object the printer lists, and the ones the
  integration builds entities from.

Your API key, the printer's serial number and any user name or password in a
camera URL are redacted automatically. A PopStatus or PopKnomi entry has its
own diagnostics with its address and last reported settings, redacted the same
way.

---

## Dashboard card

The integration ships its own dashboard card, styled like the
[Printer Tools](https://github.com/62fixolab/Printer-Tools-App) app. The
integration adds it to your dashboard resources automatically (Settings →
Dashboards → ⋮ → Resources), so there's nothing extra to install. If you manage
dashboards in YAML mode, it's loaded as an extra frontend module instead.

**Edit dashboard → Add card → search "Snapmaker U1"**, or in YAML:

```yaml
type: custom:snapmaker-u1-card
```

| Printing (light) | Printing (dark) |
|---|---|
| ![Card while printing, light theme](docs/images/card-printing-light.png) | ![Card while printing, dark theme](docs/images/card-printing-dark.png) |

| Paused (teal accent, camera hidden) | Idle with filament alert (blue accent) |
|---|---|
| ![Card while paused](docs/images/card-paused-dark.png) | ![Card while idle with a filament runout alert](docs/images/card-idle-light.png) |

What it shows:
- 📷 **Live camera** at the top. Tap it to open the full camera view. If live
  video isn't available, it falls back to a snapshot every 5 seconds.
- 🟠 **Status pill**: Printing, Paused, Complete, Ready, Error or Offline.
- ⭕ **Progress ring** with the file name, layer (e.g. 142 / 230), time
  remaining, ETA and elapsed time.
- 🌡️ **Temperature tiles** for each nozzle (T0–T3, with the active tool
  highlighted), the bed, the chamber and the Panda Breath (if present).
  Tap a tile to set its target. The chamber heater tile shows **Drying** with
  the time left, **Fault** or **Offline** when that applies.
- 🔥 **Chamber heater presets**: one-tap filament buttons (PLA, ABS, PC, …) for a
  Panda Breath / DragonBreath ([details](#filament-presets)).
- 🌬️ **Top Cover**: one-tap Off / Cooling / Keep warm buttons and the filter
  life, if the official Top Cover is fitted ([details](#official-top-cover)).
- 🎨 **Loaded filament** on each nozzle tile: a colour dot and the material
  (e.g. `PLA Basic`). A dashed ring means the nozzle is empty.
- **Speed, flow and fan** at a glance. Tap to adjust.
- ⚠️ **Alerts** for printer errors and filament runout.
- 🎛️ **Controls**: Pause/Resume, Cancel, Light, Filter (Panda Breath), Status
  bar (opens the PopStatus panel), Screen (Extended Firmware remote screen), Home and E-Stop.
  Cancel and E-Stop need a second tap to confirm.

Options (all optional; all except `chamber_presets` are also in the visual editor):

| Option | Default | Description |
|---|---|---|
| `entry_id` | first printer | Which printer to show, if you have more than one |
| `title` | printer name | Card title |
| `accent_color` | `theme` | `theme`, `orange`, `blue`, `green`, `purple`, `red`, `teal`, `pink`, or any CSS color like `"#ff6600"` |
| `show_camera` | `true` | Show the camera feed |
| `camera_mode` | `live` | `live` video or `snapshot` (refreshed every 5 seconds) |
| `show_controls` | `true` | Show the control buttons |
| `show_chamber_presets` | `true` | Show filament preset buttons for a Panda Breath / DragonBreath |
| `show_top_cover` | `true` | Show the Top Cover mode buttons and filter life |
| `chamber_presets` | see below | Your own preset list (YAML only), e.g. `[{name: ABS, temp: 55}, {name: PLA, temp: 0}]` |

Example:

```yaml
type: custom:snapmaker-u1-card
title: Living Room U1
accent_color: orange
camera_mode: live
```

Light and dark mode follow your Home Assistant theme. Renamed entities keep
working, because the card looks entities up through the integration rather
than by entity ID.

---

## Filament type and colour

The U1 knows what's loaded in each nozzle. With Snapmaker spools it reads
the RFID tag; with other spools it uses what you picked on the touchscreen.
The integration reads this from the printer (Klipper's `print_task_config`
object), so it works on stock firmware with no setup.

Each nozzle gets a **T0–T3 Filament** sensor:

| | Example |
|---|---|
| State | `PLA Basic`, `PETG`, or `Empty` |
| `color` | `#FF6A00` (`null` while unknown) |
| `alpha` | `255` (transparency, 0–255) |
| `material` / `sub_type` | `PLA` / `Basic` |
| `vendor` | `Snapmaker` |
| `loaded` | `true` when filament is in the nozzle |
| `official` | `true` for a Snapmaker RFID spool |
| `manufacturer`, `diameter`, `spool_weight`, `spool_length`, `drying_temperature`, `drying_time`, `nozzle_temperature_min` / `_max`, `bed_temperature`, `manufactured`, `sku` | From the spool's RFID tag, when the tag has them |

It updates live when you load or change a spool. Example template:

```yaml
{{ state_attr('sensor.<printer>_t0_filament', 'color') }}
```

Notes:
- Third-party spools don't have a Snapmaker RFID tag, so their type and
  colour only appear after you set them on the printer's touchscreen.
- Multi-colour (gradient) spools show their first colour.
- The RFID values are passed on as the tag stores them. `diameter` is
  assumed to be stored in hundredths of a millimetre (175 → 1.75); this
  hasn't been checked against a real tag yet.

---

## Panda Breath / DragonBreath chamber heater

If you run the [U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware)
and have enabled a BIQU **Panda Breath** (or **DragonBreath**) in its Firmware
Config page (`http://<printer-ip>/firmware-config/`), the printer's Klipper
controls the heater. This integration picks it up automatically, with no
extra setup:

| Entity | What it does |
|---|---|
| `sensor.<printer>_panda_breath_temperature` | Chamber heater temperature (attributes: target, power, max_temp) |
| `number.<printer>_panda_breath_target` | Set the chamber target (°C). `0` turns heating off; any other value must be between the heater's Klipper `min_temp` and `max_temp` (e.g. 15–70 °C) |
| `switch.<printer>_dragonbreath_filter` | Filter fan (DragonBreath). The device may refuse to turn it on while heating |
| `binary_sensor.<printer>_panda_breath_connected` | Whether the printer can reach the heater over Wi-Fi (both devices) |

With current Extended Firmware, the heater's Klipper module also reports the
device's own state, which adds:

| Entity | What it does |
|---|---|
| `binary_sensor.<printer>_panda_breath_drying` | Panda Breath filament drying is running (attributes: temperature, hours, remaining_seconds) |
| `sensor.<printer>_panda_breath_drying_time_left` | Minutes of drying left (`0` when not drying) |
| `number.<printer>_panda_breath_drying_temperature` / `_drying_time` | Drying settings for the next cycle (20–80 °C, 1–12 h; default 55 °C, 6 h). Kept in Home Assistant across restarts |
| `button.<printer>_panda_breath_start_drying` / `_stop_drying` | Start a drying cycle with those settings / stop it |
| `binary_sensor.<printer>_dragonbreath_fault` | DragonBreath fault or safety hold (attributes: reason, inhibited, chamber_sensor, heater_element). A latched fault keeps the heater off until reset |
| `button.<printer>_dragonbreath_reset_fault` | Clear a latched DragonBreath fault (`DRAGONBREATH_RESET`) |
| `sensor.<printer>_dragonbreath_heater_element` / `_blower` / `_firmware` | Heater element temperature, blower % (attribute: reason) and device firmware. Disabled by default; enable them on the device page |

On the dashboard card it appears as a **Panda Breath** temperature tile (tap
to set the target) and a **Filter** button. The tile shows **Drying** with the
time left, **Fault** in red, or **Offline** when the printer can't reach the
heater.

![Chamber heater tiles: DragonBreath fault and Panda Breath drying](docs/images/card-chamber-status.png)

### Filament drying (Panda Breath)

Set **Drying Temperature** and **Drying Time**, then press **Start Drying**.
Drying runs on the Panda Breath itself, so the chamber heater target stays at
0 while it runs. It needs BIQU's stock Panda Breath firmware; DragonBreath has
no drying mode. To get a message when drying is done:

```yaml
automation:
  - alias: "Filament drying finished"
    trigger:
      - platform: state
        entity_id: binary_sensor.<printer>_panda_breath_drying
        from: "on"
        to: "off"
    action:
      - service: notify.notify
        data:
          message: "Filament drying is done."
```

### DragonBreath faults

DragonBreath turns the heater off on its own when something is wrong (e.g. an
over-temperature heater element or a lost link to Klipper) and stays off
until the fault is cleared. **DragonBreath Fault** turns on when that happens,
with the reason as an attribute. Fix the cause, then press **Reset Fault**.

Notes:
- After you enable the heater on the printer, the integration picks it up by
  itself once Klipper restarts (it reloads when new Klipper objects appear).
  If it doesn't show up, reload the integration.
- Any Klipper `heater_generic` is treated as a chamber heater, and any
  `output_pin` with "filter" or "breath" in its name as a filter switch.
- With **stock** U1 firmware the Panda Breath isn't visible to the printer.
  In that case, use the Panda Breath's own firmware 1.0.4 MQTT /
  Home Assistant discovery instead.

### Filament presets

The card shows a row of one-tap presets under the temperature tiles. Tap a
filament type and the chamber heater goes to its recommended temperature:

| Preset | Chamber target |
|---|---|
| PLA, TPU | Off (these print best in a cool chamber) |
| PETG | 35 °C (a little warmth helps layer adhesion, far below where PETG softens) |
| ABS, ASA | 50 °C |
| PA (nylon) | 55 °C |
| PC | 60 °C |

- The preset that's currently set is highlighted (Off presets in grey), and a small dot marks
  the filament type that's loaded in a nozzle.
- Targets are kept within the heater's minimum and maximum from the printer's config.
- To use your own values, set `chamber_presets` in the card's YAML (⋮ → *Show code editor*):

```yaml
type: custom:snapmaker-u1-card
chamber_presets:
  - name: PETG
    temp: 40
  - name: ABS
    temp: 55
  - name: PC
    temp: 60
```

---

## Print history and maintenance

### Print history totals

The printer keeps a history of every job. These sensors show its lifetime
totals and update when a print ends:

| Sensor | What |
|---|---|
| Total Prints | Number of jobs started |
| Total Print Time | Hours spent printing |
| Total Filament Used | Filament used by all prints (shown in metres) |
| Longest Print | The longest single print (diagnostic) |
| Total Job Time | Like Total Print Time, but including heating and pauses. **Disabled by default** |

They're there when the printer's Moonraker has its history component, which
stock U1 firmware has.

### List print history

`snapmaker_u1.list_print_history` returns the jobs themselves, newest first:

```yaml
action: snapmaker_u1.list_print_history
data:
  device_id: <your printer's device ID>
  limit: 5
response_variable: history
```

```yaml
jobs:
  - filename: benchy.gcode
    status: completed
    start_time: "2026-12-19T18:02:11+00:00"
    end_time: "2026-12-19T18:58:40+00:00"
    print_duration: 3120
    total_duration: 3389
    filament_used: 4211.3
    file_exists: true
    job_id: "00002A"
  - filename: cube.gcode
    status: cancelled
    ...
```

`status` is Moonraker's, such as `completed`, `cancelled`, `error`,
`klippy_shutdown` or `in_progress` (still printing). Durations are in
seconds, `filament_used` in millimetres, and times are `null` when unknown
(a job still running has no `end_time`). Use `file_exists` to check that a
job can be printed again with `start_print`, for example
`filename: "{{ history.jobs[0].filename }}"`. A printer without Moonraker's
history component answers with an error.

### Maintenance counters

The U1 doesn't keep usage statistics for its heaters or fans (it does count
tool changes, see **T0–T3 Tool Changes**), so Home Assistant counts them
while it's running:

| Sensor | Counts |
|---|---|
| T0–T3 Heater Time | Time the nozzle's heater had a target temperature |
| T0–T3 Filament Total | Filament pushed through that nozzle (the print's filament use while that tool was active) |
| T0–T3 Part Fan Run Time | Time that toolhead's part-cooling fan ran. Klipper's part fan is the active toolhead's fan, so the time goes to the tool that was active |
| Part Fan Run Time | Time any part-cooling fan was running |

They're diagnostic sensors under the printer's device, saved across
restarts, and only count while Home Assistant can see the printer (counting
starts when you install 1.19.0). After replacing a nozzle or fan, press its
**Reset T*n* Counters** / **Reset Part Fan Counter** button to start again
(**Reset T*n* Counters** also clears that toolhead's part fan time).
Filament is put on the tool that was active when the printer reported it, so
a few millimetres around a tool change can land on the wrong nozzle: fine for
maintenance reminders, not for exact accounting.

Example: remind me after 200 heater hours on T0.

```yaml
automation:
  - alias: "U1 T0 nozzle check"
    trigger:
      - platform: numeric_state
        entity_id: sensor.snapmaker_u1_t0_heater_time
        above: 200
    action:
      - service: notify.mobile_app_my_phone
        data:
          message: "T0 has 200 heater hours. Check the nozzle, then press Reset T0 Counters."
```

## Firmware updates

A **Firmware** update entity shows the firmware the printer runs. When the
printer is signed in to Snapmaker Cloud, Home Assistant asks it every 6 hours
whether Snapmaker offers newer firmware and shows the new version (with a
release-notes link when Snapmaker gives one).

- The printer does the check itself, through its own Snapmaker Cloud
  connection. On a printer that isn't signed in, the entity shows the
  installed version and the latest version stays *unknown*.
- Install updates on the touchscreen or in the Snapmaker app. Home Assistant
  doesn't flash firmware.
- Snapmaker doesn't document the printer's answer to this check. The
  integration reads the format Snapmaker's update service uses; if your
  printer answers differently, the latest version stays unknown. Turn on
  debug logging for `custom_components.snapmaker_u1` to see the answer, and
  please open an issue with it.

## Snapmaker firmware features

The U1's own firmware adds Klipper objects that stock Klipper doesn't have.
The integration reads them when the printer reports them, so these entities
only appear on a U1 (stock or Extended Firmware) that has them.

> **Not yet tested on a printer.** The field names and commands come from
> Snapmaker's published U1 Klipper and Moonraker source. Please open an issue
> if one of these entities shows the wrong value.

| Entity | What it shows or does |
|---|---|
| **Print Error** | The printer's error message (e.g. a toolhead or detection fault), Klipper's error text when there's no coded error, or `none`. `code`, `id`, `index` and `level` as attributes |
| **Activity** | What the machine is doing: `idle`, `printing`, `bed_leveling`, `auto_load`, `flow_calibration` and so on, with the current step as the `action` attribute |
| **T0–T3 Nozzle Diameter** | The nozzle size set for that toolhead |
| **T0–T3 Tool Changes** | The printer's own count of tool changes, with `retries` and `errors` as attributes |
| **T0–T3 Feeder** / **T0–T3 Feeder Problem** | The filament feeder's state (e.g. `load_finish`) with its action, error and auto-feed setting; the problem sensor turns on when the feeder reports an error |
| **Interrupted Print** / **Resume Interrupted Print** | On when a power cut interrupted a print the printer can resume. The button (`SDCARD_PRINT_PL_RESTORE`) resumes it, and is only available while the printer is idle |
| **Rescan T0–T3 Spool** | Reads the spool's RFID tag again (`FILAMENT_DT_UPDATE`) |
| **Cavity Fan** | The cavity fan's speed (`SET_FAN_SPEED FAN=cavity_fan`) |
| **CPU Temperature** / **CPU Usage** / **Memory Usage** | The printer computer's CPU temperature, CPU load and RAM in use (updated at most once a minute) |
| **Free Storage** | Free space for G-code files, with the `total` as an attribute. Read with Snapmaker's `get_userdata_space` call, or from the file list on printers without it |
| **Last Job** | The newest job in the print history, with its `status` and `end_time` |
| **Cloud Download** | A file the printer is downloading from the Snapmaker app or cloud: `downloading`, `extracting`, `ready`, `error`, `cancel` and so on, or `idle`. It keeps the last event's state (e.g. `ready`) until the next download. Attributes: `percent`, `file`, `auto_start` (prints when done) and the printer's `message` |
| **Timelapse Recording** | On while the printer's own timelapse records (`timelapse.is_active`) |
| **Reboot Printer** | Reboots the printer's computer. Not available during a print, a firmware upgrade, a calibration or a filament load |

### Print preferences

Switches for what the printer does around a print it starts, the same
options as on the touchscreen (`SET_PRINT_PREFERENCES`):

| Switch | |
|---|---|
| Auto Bed Leveling, Flow Calibration, Vibration Compensation | Calibrations before a print |
| Record Timelapse | The printer's own timelapse |
| Auto Refill Filament / Refill Ignores Color | Continue from another spool of the same filament when one runs out |
| Tangle Detection, with **Tangle Sensitivity** (`low` / `medium` / `high`) | Stop when the filament tangles |
| Light Off After Print | Turn the cavity light off when a print ends |

**T0–T3 Tangle Detection Factor** (0.5–5, default 1.0) sets how much
filament slip counts as a tangle for that toolhead
(`SET_FILAMENT_ENTANGLE_DETECT_FACTOR`): higher means fewer false alarms
but later detection. The printer keeps the value across restarts.

They apply to prints started from the touchscreen or from Home Assistant.
A print started from the Snapmaker app or Orca sends its own choices.
The printer won't change the calibration and timelapse switches during a
print, so those are unavailable until it finishes.

### AI detection

The camera's checks (`DEFECT_DETECTION_CONFIG`): **AI Detection** (all
checks on or off), **AI Spaghetti Detection**, **AI Plate Check** (is the
plate clear before a print), **AI Residue Check**, and **AI Detection
Sensitivity** (`low` / `high`). The nozzle check has no setting command, so
it isn't offered.

## Official Top Cover

The Snapmaker U1 **Top Cover** (with its air purifier) works with **stock**
firmware 1.3.0 or later, and with the Extended Firmware. Once the cover is
plugged in, the integration adds:

| Entity | What it does |
|---|---|
| `select.<printer>_top_cover_mode` | **Off**, **Cooling** (exhaust fan; speeds up above 42 °C, for PLA / PETG / TPU), **Keep warm** (filtered circulation with no exhaust, for ABS / ASA / PC) or **Preheat**. Same settings as Snapmaker's slicer |
| `number.<printer>_top_cover_exhaust_fan` | Exhaust fan speed, 0–100 % |
| `number.<printer>_top_cover_circulation_fan` | Circulation (filter) fan speed, 0–100 %. `0` switches it off straight away |
| `sensor.<printer>_top_cover_filter_used` | Hours the filter has been used |
| `sensor.<printer>_top_cover_filter_life` | Filter life left in %, based on Snapmaker's 720-hour recommendation |
| `sensor.<printer>_top_cover_circulation_fan_rpm` | Circulation fan speed (RPM) |
| `button.<printer>_reset_top_cover_filter` | Press after fitting a new filter |

![Top Cover controls on the dashboard card](docs/images/card-top-cover.png)

On the dashboard card it appears as a **Top Cover** row with Off / Cooling /
Keep warm buttons and the filter life (red below 10 %). Tap the filter life
for its history.

Notes:
- Plugging the cover in or removing it is detected automatically: the
  integration reloads and adds or removes these entities.
- A print's own start G-code can still change the mode. Snapmaker's slicer sets it
  from the filament type, so the setting in Home Assistant is a manual
  override, not a permanent one.
- The printer turns the purifier off by itself a few minutes after a print ends.

Example automation, a reminder when the filter is nearly used up:

```yaml
automation:
  - alias: "U1 Top Cover filter reminder"
    trigger:
      - platform: numeric_state
        entity_id: sensor.snapmaker_u1_top_cover_filter_life
        below: 10
    action:
      - service: notify.mobile_app_your_phone
        data:
          message: "Time to replace the Snapmaker U1 Top Cover filter."
```

---

## BIQU PopStatus light bar

The [BIQU PopStatus](https://biqu.equipment/products/biqu-popsatus-rhythm-sync-led)
is a separate Wi-Fi light bar that shows the printer's status. To control it
from Home Assistant, add it as its own entry: **Settings → Devices & Services →
Add Integration → Snapmaker U1 → BIQU PopStatus light bar**. Enter its IP
address (or `PopStatus.local`) and pick the printer it belongs to. Home
Assistant checks it can reach the light bar before saving.

It appears as its own **PopStatus** device, linked to the printer:

| Entity | What it does |
|---|---|
| `light.popstatus_light` | Turn the light bar on or off and set its brightness. Brightness applies in **Simple** mode; in Advanced mode, each printer state's effect has its own brightness, set in the PopStatus web UI |
| `select.popstatus_light_mode` | **Simple** (one light style) or **Advanced** (an effect per printer state) |
| `binary_sensor.popstatus_printer_connection` | On while the PopStatus is connected to the printer |

On the dashboard card of the printer you picked, it adds a **Status bar**
button. Tap it to open the PopStatus panel:
- **On / Off**
- **Brightness** slider (Simple mode; in Advanced mode each effect has its own
  brightness, so the slider is dimmed)
- **Simple / Advanced** light mode
- whether it's **connected to the printer**
- **More settings** (Home Assistant's light dialog) and **Effects & colours**
  (opens the PopStatus web page)

Tap **Status bar** again to close it.

| PopStatus panel on the card | PopStatus controls in Home Assistant |
|---|---|
| ![Snapmaker U1 card with the PopStatus panel open](docs/images/popstatus-card.png) | ![PopStatus light, light mode and printer connection](docs/images/popstatus-controls.png) |

Notes:
- The PopStatus still needs to be set up and connected to your printer with
  BIQU's app or its own web page (`http://PopStatus.local`) first. Home Assistant
  only controls the light.
- Effects and colours per printer state are set in the PopStatus web UI.
- It works independently of the printer: its controls load and stay usable
  even when the printer is switched off. They show `unavailable` only when the
  light bar itself can't be reached.
- It's controlled over the same local WebSocket its web page uses (tested
  against its firmware 1.0.0).
- To change its address or printer, use **⋮ → Reconfigure** on its entry. To
  remove it, delete the entry.

Example automation: switch the light bar on when a print starts, and off
30 minutes after it ends (finished, cancelled or failed). `mode: restart`
means a new print that starts within those 30 minutes keeps it on.
Replace `YOUR_PRINTER_DEVICE_ID` with your printer's device ID, so other
printers' prints don't switch it: open the printer under **Settings → Devices
& Services → Devices**; the ID is the last part of the page's address.

```yaml
automation:
  - alias: "PopStatus on while printing"
    mode: restart
    trigger:
      - platform: event
        event_type: snapmaker_u1_print_started
        event_data:
          device_id: YOUR_PRINTER_DEVICE_ID
        id: started
      - platform: event
        event_type:
          - snapmaker_u1_print_complete
          - snapmaker_u1_print_cancelled
          - snapmaker_u1_print_failed
        event_data:
          device_id: YOUR_PRINTER_DEVICE_ID
        id: ended
    action:
      - choose:
          - conditions:
              - condition: trigger
                id: started
            sequence:
              - service: light.turn_on
                target:
                  entity_id: light.popstatus_light
                data:
                  brightness_pct: 100
          - conditions:
              - condition: trigger
                id: ended
            sequence:
              - delay: "00:30:00"
              - service: light.turn_off
                target:
                  entity_id: light.popstatus_light
```

---

## BIQU PopKnomi status display

The [BIQU PopKnomi](https://biqu.equipment/products/biqu-popknomi-for-snapmaker-u1)
is a small round Wi-Fi screen that shows the printer's status. Add it like the
PopStatus: **Settings → Devices & Services → Add Integration → Snapmaker U1 →
BIQU PopKnomi status display**, then enter its IP address and pick the printer
it belongs to.

It appears as its own **PopKnomi** device, linked to the printer:

| Entity | What it does |
|---|---|
| `select.popknomi_print_progress_display` | What it shows while printing: **Printing data only**, **GIF only**, **Data and GIF alternately** or **Percentage over GIF** |
| `select.popknomi_error_display` | How errors are shown: **Off**, **QR code** or **GIF** |
| `select.popknomi_screen_off` | When the screen turns off: **Never**, **On standby** or **After 30 minutes idle** |
| `binary_sensor.popknomi_printer_connection` | On while the PopKnomi is connected to the printer |

<img src="docs/images/popknomi-controls.png" alt="PopKnomi print progress display, error display, screen off and printer connection" width="444">

Notes:
- Set it up and connect it to your printer with BIQU's app or its own web page
  first. GIFs and colours are managed there too.
- Like the PopStatus, it works independently of the printer and uses the same
  local WebSocket as its web page (tested against its firmware 01.00.00.01).

Example automation: let the screen turn off on standby at night (22:00), and
keep it on during the day (from 07:00).

```yaml
automation:
  - alias: "PopKnomi screen off at night"
    trigger:
      - platform: time
        at: "22:00:00"
        id: night
      - platform: time
        at: "07:00:00"
        id: morning
    action:
      - service: select.select_option
        target:
          entity_id: select.popknomi_screen_off
        data:
          option: "{{ 'standby' if trigger.id == 'night' else 'never' }}"
```

---

## Extended Firmware extras

The [U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware)
adds features that the integration picks up by itself once they're enabled
(most are in its Firmware Config page, `http://<printer-ip>/firmware-config/`).
Nothing appears for features that aren't enabled. The Panda Breath /
DragonBreath chamber heater has [its own section](#panda-breath--dragonbreath-chamber-heater).

![Card with the Screen button](docs/images/card-screen-button.png)

### Second (USB) camera

Every camera the printer lists in Moonraker becomes a camera entity. The
internal camera stays `camera.<printer>_webcam`; a USB camera (enabled under
**Camera** in Firmware Config, served at `/webcam2/`) appears as
`camera.<printer>_webcam_usb`. The touchscreen mirror ("gui") isn't treated as
a camera.

### RTSP streams

With **RTSP** enabled in Firmware Config, the printer serves H.264 streams at
`rtsp://<printer-ip>:8554/stream` (internal camera) and `:8555` (USB camera).
The integration checks for them at startup; when found, the camera uses the
RTSP stream for its live view, so you get smooth video and can record clips
with Home Assistant. Its `rtsp_url` attribute shows the stream in use.
Reload the integration after turning RTSP on or off. Since 1.17.0 the
integration loads Home Assistant's `stream` component itself, so this works
without `default_config:` in `configuration.yaml`.

### Exclude object

If your slicer labels objects (*Exclude objects* in Orca / Snapmaker Orca) and
Klipper has `[exclude_object]`, you get:

| Entity | What it does |
|---|---|
| `sensor.<printer>_current_object` | The object being printed; attributes list all `objects` and the `excluded_objects` |
| `select.<printer>_exclude_object` | Pick an object to stop printing it. **This takes effect immediately and can't be undone for this print.** Only available while printing |

The `snapmaker_u1.exclude_object` service does the same from automations or
scripts (`name`: an entry from the sensor's `objects` attribute).

### Spoolman active spool

With [Spoolman](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware/blob/main/docs/spoolman.md)
set up in Moonraker, `number.<printer>_active_spool` shows the ID of the spool
Moonraker is tracking and lets you change it (`0` clears it). Spoolman then
deducts the filament used by each print from that spool. For spool details
(weight left, colour, ...), use Home Assistant's Spoolman integration.

### Timelapse

The Extended Firmware lists the printer's own timelapse recordings (made when
timelapse is on in the slicer or on the touchscreen) in Moonraker's
`timelapse` folder:

| Entity | What it does |
|---|---|
| `sensor.<printer>_last_timelapse` | File name of the newest timelapse video; its `url` attribute is a download link. Updates when a new video appears (checked again for a few minutes after each print, while it's still being written) |
| `switch.<printer>_timelapse` | Record a timelapse of each print on or off. Only with the full [moonraker-timelapse](https://github.com/mainsail-crew/moonraker-timelapse) plugin; the Extended Firmware ships a stub that can't switch recording, so there the switch doesn't appear |

Example: send the timelapse link when a video is ready.

```yaml
automation:
  - alias: "U1 timelapse ready"
    trigger:
      - platform: state
        entity_id: sensor.snapmaker_u1_last_timelapse
    condition:
      - condition: template
        value_template: "{{ trigger.to_state.state not in ['unknown', 'unavailable'] }}"
    action:
      - service: notify.mobile_app_your_phone
        data:
          message: "Timelapse ready: {{ state_attr('sensor.snapmaker_u1_last_timelapse', 'url') }}"
```

To keep a copy, call `snapmaker_u1.save_timelapse` in the same automation. It
saves the newest video to the media folder (**Media → My media →
snapmaker_u1**), where it outlives the printer's small storage and is included
in Home Assistant's backups:

```yaml
      - service: snapmaker_u1.save_timelapse
        data:
          device_id: <your printer's device ID>
```

### List files

`snapmaker_u1.list_files` returns the printer's G-code files, newest first:

```yaml
action: snapmaker_u1.list_files
data:
  device_id: <your printer's device ID>
response_variable: printer_files
```

```yaml
files:
  - path: .udisk/benchy.gcode
    size: 1843921
    modified: "2026-12-19T18:02:11+00:00"
  - path: cube.gcode
    size: 512334
    modified: "2026-12-02T09:41:00+00:00"
```

Use a `path` with `start_print`, `move_file` or `delete_file`, for example
`filename: "{{ printer_files.files[0].path }}"` to start the newest file.

### Remote screen

With **Remote Screen Access** enabled, the dashboard card gets a **Screen**
button that opens the printer's touchscreen (`http://<printer-ip>/screen/`) in
a new tab, where you can view and use it.

---

## Installation

### Requirements
- **Home Assistant 2026.11.2 or later.** It's the version the tests run
  against, and HACS won't offer this integration on older releases.
- A Snapmaker U1 (stock or
  [Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware))
  that Home Assistant can reach on your local network. No Snapmaker account
  or cloud connection is needed.
- [HACS](https://hacs.xyz/) for the recommended install.

### HACS (recommended)
1. In HACS → **Integrations** → three-dot menu → **Custom repositories**
2. Add this repository URL, category **Integration**
3. Search for "Snapmaker U1" and install
4. Restart Home Assistant

### Manual
1. Copy the `custom_components/snapmaker_u1` folder into your HA
   `config/custom_components/` directory.
2. Restart Home Assistant.

---

## Configuration

1. Go to **Settings → Devices & Services → Add Integration**
2. Search for **Snapmaker U1**
3. Choose what to add:
   - **Snapmaker U1 printer**
   - **BIQU PopStatus light bar** ([details](#biqu-popstatus-light-bar))
   - **BIQU PopKnomi status display** ([details](#biqu-popknomi-status-display))
   A U1 on the same network is usually found automatically: it shows up
   under **Discovered** on that page, so you only confirm it (and enter an
   API key if your printer needs one). Discovery also keeps track of the
   printer's IP address: if it changes (DHCP), the entry follows it once
   the new address reports the same serial number. It doesn't when you set
   the printer up by hostname, or with an API key (the key isn't sent to an
   address just because something announced the serial there). For a
   printer with an API key, a **repair** appears under *Settings → System →
   Repairs* instead: confirm it to move the printer once the new address
   reports the same serial number and accepts the key, or reconfigure the
   entry yourself.
   Printers are recognised by their serial number, so adding the same
   printer again by hostname or another address says it's already set up,
   and a discovery you dismissed stays dismissed when its address changes.
4. For a printer, enter:
   - **IP Address**: the local IP of your printer (e.g. `192.168.1.42`).
     A pasted web address such as `http://192.168.1.42/` or `192.168.1.42:7125`
     works too: the port in it replaces the Port field
   - **Port**: `80` by default (Moonraker is proxied through nginx)
   - **API Key**: leave blank unless you have configured Moonraker authentication

The integration tests the connection before saving. If it succeeds, all
entities are created immediately. If the printer rejects the API key, the form
says so (instead of "Cannot connect"), so you know to check the key rather
than the address. Add the printer first, so a PopStatus or
PopKnomi can be linked to it. Run **Add Integration** again for each extra
printer or accessory.

- **Changed an IP address?** Use **⋮ → Reconfigure** on that printer's (or
  accessory's) entry. Since 1.18.0 the entities, their history and your
  automations stay as they are; before that a new address created a second set
  of entities (`…_2`). Updating to 1.18.0 moves existing entities over without
  renaming them. If you already changed the address on an older version, the
  `…_2` entities are the ones that carry on; delete the old unavailable ones
  under the device. Going back to a version before 1.18.0 after updating
  creates a new set of entities again.
- **Polling interval**: **Configure** on a printer entry sets how often state is
  refreshed while the WebSocket is unavailable: 10–300 seconds, 30 by default.
- **Refresh interval**: **Configure → Refresh interval** limits how often live
  WebSocket updates reach Home Assistant, to cut history and log growth from
  fast-changing values: 0–300 seconds. `0` (the default) passes every update
  through.
  Klipper connection state, print state, filament sensors and the light
  always update at once. Other updates that arrive inside the interval are
  held, and the latest values are sent when the interval ends.
- **Temperature unit**: **Configure → Temperature unit** picks the unit for
  every printer temperature (sensors, setpoints, the dashboard card and its
  presets). It defaults to **°C**, the usual unit for 3D printing, even if
  Home Assistant itself is set to °F. Choose °F, or *Home Assistant default*
  to follow your system setting.

---

## Authentication

The stock U1 firmware configures Moonraker with trusted LAN clients, so **no
API key is required** if Home Assistant is on the same network as the printer.

If you use the
[Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware)
with forced logins enabled, generate an API key in Moonraker and paste it into
the API Key field.

If the printer later rejects the key (it was regenerated, or logins were turned
on), Home Assistant shows a **Reauthenticate** prompt under
*Settings → Devices & services* where you can enter the new key, instead of
retrying the connection forever (1.17.0 and later).

---

## Automations

Device triggers are available under the printer's device: **Print started**,
**Print complete**, **Print failed**, **Print paused**, **Print cancelled**,
**First layer started**, **First layer complete** and **Pause at layer
failed**. The same moments fire these events:

| Event | When |
|---|---|
| `snapmaker_u1_print_started` | A print starts |
| `snapmaker_u1_print_complete` | A print finishes |
| `snapmaker_u1_print_failed` | A print errors |
| `snapmaker_u1_print_paused` | A print is paused |
| `snapmaker_u1_print_cancelled` | A print is cancelled |
| `snapmaker_u1_first_layer_started` | Heating and probing are done and the first layer is being printed |
| `snapmaker_u1_first_layer_complete` | The first layer is down (the second layer started); a good time to check the camera |
| `snapmaker_u1_pause_at_layer_failed` | **Pause at Layer** reached its layer but the printer did not pause; carries `entry_id`, `device_id`, `layer` and `error` only |

Each event carries the printer's `entry_id` and `device_id`, the `state`,
`filename`, `print_duration` and `total_duration` (seconds), `filament_used`
(mm), `filament_weight` (grams, from the file; `null` when unknown) and
`progress` (%). `snapmaker_u1_print_failed` also carries the printer's error
`message`.

A print starts heating as soon as it's started: the time between **Print
started** and **First layer started** is the preheat and probing. The layer
triggers need the print file to report layers (`SET_PRINT_STATS_INFO
CURRENT_LAYER=...` in the slicer's layer-change G-code); without that, they
don't fire.

Events fire when the state changes while Home Assistant is watching. Restarting
Home Assistant or reloading the integration doesn't fire them again for a print
that already finished or started (before 1.18.0 a restart repeated
`print_complete`).

Example: notify when a print is done.

```yaml
automation:
  - alias: "U1 print finished"
    trigger:
      - platform: event
        event_type: snapmaker_u1_print_complete
    action:
      - service: notify.notify
        data:
          message: >-
            {{ trigger.event.data.filename }} is done after
            {{ (trigger.event.data.total_duration / 3600) | round(1) }} h,
            using {{ (trigger.event.data.filament_used / 1000) | round(2) }} m
            of filament.
```

You can also trigger on the **Print State** sensor. In the automation editor,
pick *Entity → State*, choose Print State, and select a state such as
*Printing* or *Complete*. In YAML:

```yaml
automation:
  - alias: "U1 print failed"
    trigger:
      - platform: state
        entity_id: sensor.<printer>_print_state
        to: error
    action:
      - service: notify.notify
        data:
          message: "Your Snapmaker U1 print failed."
```

More examples elsewhere in this README:
- [Filament drying finished](#filament-drying-panda-breath) (Panda Breath)
- [Top Cover filter reminder](#official-top-cover)
- [PopStatus on while printing](#biqu-popstatus-light-bar)
- [PopKnomi screen off at night](#biqu-popknomi-status-display)
- [Send the timelapse link](#timelapse)

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Cannot connect" during setup | Verify the IP, confirm the printer is on and that Fluidd loads in your browser at that address |
| "The printer rejected the API key" during setup, or a **Reauthenticate** prompt | Moonraker turned down the key: it was regenerated, logins were turned on, or the key has a typo. Copy the current key from Moonraker and enter it in the prompt (or with ⋮ → Reconfigure). Leave it blank if Home Assistant is a trusted client. Needs 1.17.0 or later; older versions only showed *Retrying setup* |
| A button, switch or setpoint shows an error such as "Could not press pause: …" | The printer didn't accept the command: it's off or disconnected, Klipper isn't ready (e.g. after an emergency stop, use **Restart Klipper**), or Klipper refused it. The message after the colon is the printer's reason. Before 1.17.0 these failures were only written to the log, and the action looked like it had worked |
| Camera live view: "does not support play stream service" | Update to 1.17.0 or later, which loads Home Assistant's `stream` component itself. On older versions, add `stream:` (or `default_config:`) to `configuration.yaml` |
| Everything shows `unavailable` | The printer can't be reached (switched off, or off the network). Entities come back by themselves once it answers again; if they don't, check Klipper logs via Fluidd |
| Printer was off when Home Assistant started | Nothing to do: the integration shows *Retrying setup* and connects by itself once the printer is back on. If new heaters or sensors appear after Klipper starts, it reloads itself to add them |
| Camera shows no image / "500: Internal Server Error" snapshot | The integration couldn't get an image from the printer. Open `http://<printer-ip>/webcam/` and `http://<printer-ip>/webcam/snapshot.jpg` in a browser (use the **printer's** IP). If neither shows the camera, the printer isn't exposing its camera over HTTP. The Snapmaker app can reach the camera through its own service, so seeing the feed there doesn't guarantee an HTTP endpoint exists. The [Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware) provides `/webcam/snapshot.jpg` and a live stream. Check the camera entity's `snapshot_url` / `stream_url` attributes and the Home Assistant log (it lists every URL tried) |
| Dashboard card not in the card picker / "Custom element doesn't exist" | Update to 1.10.0 or later, **restart Home Assistant**, then hard-refresh the browser (Ctrl+Shift+R); in the mobile app, use **Reset frontend cache** in the Companion app settings. The integration adds `/snapmaker_u1_static/snapmaker-u1-card.js` to Settings → Dashboards → ⋮ → **Resources** for you (and updates an entry you added by hand). Add the card to a dashboard you created (Settings → Dashboards); newer Home Assistant versions generate the default *Overview* automatically. YAML-mode dashboards: add that URL under `lovelace: resources:` as a `module` |
| Card shows no nozzle tiles | Update to 1.7.2 or later |
| Active Tool: "Can't change tools while a print is running or paused" | Expected: switching tools mid-print would ruin it. Pause doesn't help; wait for the print to finish or cancel it |
| Print File shows "Unavailable" | Update to 1.7.1 or later (older versions misread the printer's file list). It's also unavailable while the printer isn't ready or has no files in its storage |
| PopStatus / PopKnomi entities `unavailable` | Check the device is powered and its address is still right: open `http://<address>` in a browser, and fix it with ⋮ → Reconfigure on its entry if needed. Give it a fixed IP in your router so it doesn't change. Short drops (e.g. while its web page is open) are ridden out: entities only go `unavailable` after a minute without a connection. If it keeps dropping, check its Wi-Fi signal and turn on debug logging for `custom_components.snapmaker_u1` to see why it closed |
| Top Cover entities missing | Plug the cover in and update the printer to firmware 1.3.0 or later. The entities appear by themselves once the printer detects the cover |
| Print State only offers *Any state / Unavailable / Unknown* in the automation editor | Update to 1.14.3 or later, restart Home Assistant and reload the page |
| Panda Breath entities missing | Enable it in the printer's Firmware Config page first (Extended Firmware only), then reload the integration |
| Panda Breath drying / DragonBreath fault entities missing | Update to 1.15.0 or later. They need an Extended Firmware whose heater module reports the device's state (current releases do); with older firmware only the temperature, target and filter appear. Drying is Panda Breath (stock BIQU firmware) only |
| Panda Breath / DragonBreath shows **Offline** on the card | The printer can't reach the heater over Wi-Fi. Check it's powered and give it a fixed IP in your router (Klipper connects to it by IP) |
| USB camera, RTSP, Spoolman, Last Timelapse or Screen button missing | Enable the feature in the Extended Firmware's Firmware Config page, then reload the integration (Settings → Devices & Services → Snapmaker U1 → ⋮ → Reload). They're detected when the integration starts |
| PopStatus / PopKnomi not in the Add Integration menu | Update to 1.12.0 (PopStatus) or 1.13.0 (PopKnomi) or later and restart Home Assistant |
| Sensors fill up the recorder / database | Update to 1.13.1 or later: time sensors update at most every 10 s, the ETA once a minute, and Toolhead Position is off by default. To keep a sensor out of history entirely, exclude it in the [`recorder`](https://www.home-assistant.io/integrations/recorder/) settings |
| Temperatures show 0 after startup | Klipper may still be initialising; values update within seconds once it's ready |
| Repair: "*printer* appeared at a new address" | The printer has an API key and announced itself at a new IP, so Home Assistant didn't follow it by itself ([details](#configuration)). Submit the repair to move it: the new address must report the same serial number and accept the key. If it says it can't read a serial number, wait until the printer has fully started and try again, or use ⋮ → Reconfigure. Give the printer a fixed IP in your router to avoid this |
| Repair: "*printer* did not pause at layer …" | **Pause at Layer** reached its layer but the printer refused the pause or couldn't be reached, so the print carried on. Pause it by hand. Setting Pause at Layer again clears the repair ([details](#pause-at-layer)) |
| Log warning "Error handling a WebSocket message" or "Error passing on printer data" | The integration hit something it doesn't handle, and some values may have stopped updating. Please [open an issue](https://github.com/kbaker827/ha-snapmaker-u1/issues) with the warning (it includes the details) and your [diagnostics](#diagnostics). Each distinct error is logged as a warning once; repeats go to the debug log |

---

## Technical notes

- **Protocol**: Moonraker WebSocket (JSON-RPC 2.0) + HTTP REST
- **IoT class**: `local_push` (push updates via WebSocket, no cloud dependency)
- **Reconnection**: Exponential back-off from 5 s to 60 s, always waiting between attempts (even when the printer closes the socket itself)
- **Availability**: When the connection drops, the integration polls straight away; if the printer doesn't answer, every entity (camera included) shows `unavailable` instead of its last value
- **Recorder load**: values that change with every update while printing
  (print duration, total duration, time remaining, toolhead position) are
  written at most every 10 seconds, and the ETA only when it moves by a minute
- **Extruders**: Up to 4 nozzles auto-detected (T0–T3)
- **Dashboard card**: served by the integration from `/snapmaker_u1_static/`
  and registered as a dashboard resource (an extra frontend module in YAML
  mode); it reads entities through the `snapmaker_u1/entities` websocket command
- **File list**: kept up to date from Moonraker's `notify_filelist_changed`
  details (files and folders); a full re-fetch only happens for a
  `root_update`, at most once a minute
- **Startup**: if the printer is unreachable, setup is retried automatically
- **BIQU accessories**: the PopStatus and PopKnomi are separate config entries
  (linked to a printer) that talk to each device's own local WebSocket
  (`ws://<device>/ws`), the same one its web page uses; they work whether or
  not the printer is on
- **Top Cover**: read from the stock firmware's Klipper `purifier` object;
  controlled with `SET_PURIFIER_MODE` / `SET_PURIFIER`
- **Extended Firmware extras**: cameras from `/server/webcams/list`, RTSP by
  probing ports 8554/8555, Spoolman and timelapse via Moonraker's `spoolman` /
  `timelapse` components (`/server/info`), exclude object via Klipper's
  `exclude_object` object and `EXCLUDE_OBJECT`
- **Snapmaker objects**: `machine_state_manager`, `defect_detection`,
  `filament_detect`, `filament_feed left/right`, `fan_generic cavity_fan`,
  the `exception` in `print_stats` and the print preferences in
  `print_task_config`; CPU temperature from Moonraker's
  `notify_proc_stat_update` (CPU and memory use passed on at most every
  30 s), storage from `/server/files/get_userdata_space` (or
  `/server/files/directory`), read again 10 s after files are added,
  removed or moved, cloud downloads from
  `notify_file_pull_progress`, `bed_mesh`, `timelapse` and the per-toolhead
  `filament_entangle_detect e<N>_filament`
- **Camera**: the API key is only sent to the printer's own address, not
  to a camera URL on another host; after a failed snapshot the camera
  waits 30 s before trying again; a camera added or removed on the printer
  is picked up when the integration reconnects (removing every camera
  goes back to the default `/webcam/` camera)
- **HA version**: Home Assistant 2026.11.2+ (the version the test suite runs
  against; older releases aren't tested, so HACS won't offer updates to them)
- **Icon**: shipped in `custom_components/snapmaker_u1/brand/` (light and dark,
  256 px and 512 px), which Home Assistant 2026.3+ uses automatically. Older
  versions show a generic icon. Source: `docs/images/icon-source.png` (a photo
  of the U1 with its background removed)

---

## Development

Run the tests (Home Assistant is installed as a test dependency):

```bash
pip install -r tests/requirements.txt
python -m pytest --cov=custom_components/snapmaker_u1
```

CI runs these tests plus hassfest and HACS validation on every push and pull
request.

---

## License

[MIT](LICENSE)

---

## Credits

Architecture inspired by [ha-bambulab](https://github.com/greghesp/ha-bambulab)
by Greg Hesp and Adrian Garside. Dashboard card styled after
[Printer Tools](https://github.com/62fixolab/Printer-Tools-App) by FixoLab.
Panda Breath support builds on the
[U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware)
by paxx12. Top Cover support follows Snapmaker's
[u1-klipper](https://github.com/Snapmaker/u1-klipper) purifier module, and the
PopStatus and PopKnomi protocols come from the web UIs in BIQU's published
firmware ([PopStatus](https://github.com/bigtreetech/PopStatus),
[PopKnomi](https://github.com/bigtreetech/PopKnomi)).

### Contributors

- [@MrJosu](https://github.com/MrJosu): stock firmware camera support
  (`camera.start_monitor`), found, patched and tested on a stock U1
  ([#56](https://github.com/kbaker827/ha-snapmaker-u1/issues/56)).

Moonraker API documentation: https://moonraker.readthedocs.io
