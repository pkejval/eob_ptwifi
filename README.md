# EOB PT-WIFI for Home Assistant

Custom integration for Elektrobock PT-WIFI thermostats (PT32-WiFi, PT59, PT14, BPT725, BT52W-OPT, ...).
It talks to the same cloud as the vendor app: REST login at `data.elektrobock.cz`, then MQTT over TLS to `mqtt.elbock.cz:8883`.
The protocol was reverse engineered from the vendor app and is documented in `custom_components/eob_ptwifi/protocol.py`.

> **Status: early.** Parsing and encoding are covered by unit tests, but the integration has not yet been
> run against real hardware. Please report what works and what does not.

## Install (HACS)
1. HACS -> three dots -> *Custom repositories* -> add `https://github.com/pkejval/eob_ptwifi`, category *Integration*.
2. Download *EOB PT-WIFI*, restart Home Assistant.
3. *Settings -> Devices & services -> Add integration -> EOB PT-WIFI*, sign in with your app account.

Manual: copy `custom_components/eob_ptwifi` into your `config/custom_components/`.

## Entities (per thermostat)
| Entity | What |
| --- | --- |
| `climate` | Current/target temperature (0.5 step), modes Off / Heat (manual) / Auto (weekly program), heating action |
| `select` Program | Weekly program 1-9 used in Auto mode |
| `binary_sensor` | Heating output, freeze protection, problem |
| `sensor` | External probe temperature (only if a probe is connected) |
| `number` (config) | Minimum/maximum temperature, hysteresis, temperature correction |
| `switch` (config) | Summer mode, keyboard lock |

Settings are read at start-up and every 15 minutes; every write is read back and fails loudly if the device did not accept it.

## Services (target the thermostat's `climate` entity)
- `eob_ptwifi.get_program` `{program: 1-10}` returns the program (response data).
- `eob_ptwifi.set_program` changes a program. Days that you leave out stay unchanged.
  - Programs 1-9 (heating): up to 6 switch points per day, `{time, temperature}`, times in 10 minute steps; temperature must be within the thermostat's min/max.
  - Program 10 (hot water / TUV, OpenTherm models BT52W-OPT and PT59 only): up to 3 heating windows per day, `{start_hour, end_hour, temperature}`, whole hours 0-24, no overlap; temperature within the boiler's limits (10-65 C unless the boiler reports others).
- `eob_ptwifi.get_holiday`, `eob_ptwifi.set_holiday {start, end, temperature}`, `eob_ptwifi.cancel_holiday`.

```yaml
action: eob_ptwifi.set_program
target:
  entity_id: climate.living_room
data:
  program: 1
  name: Workdays
  monday:
    - {time: "05:30", temperature: 21}
    - {time: "08:00", temperature: 18}
    - {time: "16:00", temperature: 21.5}
    - {time: "22:00", temperature: 17}
```
```yaml
action: eob_ptwifi.set_program
target:
  entity_id: climate.boiler_thermostat
data:
  program: 10
  monday:
    - {start_hour: 5, end_hour: 7, temperature: 55}
    - {start_hour: 18, end_hour: 22, temperature: 50}
```

## Program editor card
The integration registers a Lovelace card, so nothing needs to be added as a resource. Add it from the card picker
(*EOB PT-WIFI program*) or in YAML:

```yaml
type: custom:eob-ptwifi-program-card
entity: climate.living_room
hot_water: true   # show program 10 (OpenTherm models only)
```

Everything is done with the mouse:
- **Drag the top edge** of a block up or down to change its temperature.
- **Drag a vertical line** between blocks to move the switch time (10 minute steps; hot water: whole hours).
- **Double-click** the chart to add a switch point (hot water: a window); select a block and press *Remove* to delete it, or use the − / + buttons for fine steps.
- *Copy this day to…* applies a day to other days; *Save to thermostat* writes the program and verifies it by reading it back.

## Security note
The vendor app disables TLS certificate validation, so the broker certificate cannot be checked against public CAs.
The integration pins the certificate fingerprint when you add the account instead. If the cloud renews its certificate,
Home Assistant asks you to sign in again, which re-pins it.

## Not supported
- Wireless BT722 / BT725 status layout (reported as an error).
- OpenTherm / equithermal data, hot-water on/off and target temperature (only the TUV *program* is supported), device Wi-Fi setup, firmware update, factory reset (deliberately left out).
- Cancelling a holiday on older devices that do not report the "planned" flag.

## Development
Pure protocol tests: `python -m unittest discover -s tests`.
