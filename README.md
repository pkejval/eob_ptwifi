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
- `eob_ptwifi.get_program` `{program: 1-9}` returns the program (response data).
- `eob_ptwifi.set_program` changes a program. Days that you leave out stay unchanged; each day has up to 6 switch points, times in 10 minute steps.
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
A visual program editor card is planned once the services are confirmed on real devices.

## Security note
The vendor app disables TLS certificate validation, so the broker certificate cannot be checked against public CAs.
The integration pins the certificate fingerprint when you add the account instead. If the cloud renews its certificate,
Home Assistant asks you to sign in again, which re-pins it.

## Not supported
- Wireless BT722 / BT725 status layout (reported as an error).
- OpenTherm / equithermal data, hot-water (TUV) program, device Wi-Fi setup, firmware update, factory reset (deliberately left out).
- Cancelling a holiday on older devices that do not report the "planned" flag.

## Development
Pure protocol tests: `python -m unittest discover -s tests`.
