"""Tests of the pure protocol module (no Home Assistant needed)."""

import base64
import datetime as dt
import importlib.util
import pathlib
import sys
import unittest

_PATH = (
    pathlib.Path(__file__).parent.parent
    / "custom_components"
    / "eob_ptwifi"
    / "protocol.py"
)
_spec = importlib.util.spec_from_file_location("eob_protocol", _PATH)
p = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = p  # dataclasses needs the module registered
_spec.loader.exec_module(p)


class FrameTests(unittest.TestCase):
    def test_build_plain_frame(self):
        self.assertEqual(
            p.build_frame(p.SET_DESIRED_TEMP, bytes((43,)), device_type=18),
            bytes((0, 27, 0, 1, 43)),
        )

    def test_build_base64_frame(self):
        raw = p.build_frame(p.GET_THERM_SETTINGS, device_type=0)
        self.assertEqual(base64.b64decode(raw), bytes((0x80, 2, 0, 0)))

    def test_parse_roundtrip(self):
        key = p.SETTINGS["max_temp"].get
        raw = p.build_frame(key, bytes((60,)), device_type=10)
        self.assertEqual(p.parse_frame(raw, 10), (key, bytes((60,))))

    def test_parse_rejects_garbage(self):
        self.assertIsNone(p.parse_frame(b"!!!", 0))
        self.assertIsNone(p.parse_frame(b"\x80\x02", 18))

    def test_topics_and_login(self):
        self.assertEqual(p.mqtt_login(123), "PTWIFI_000123")
        self.assertEqual(p.publish_topic(123), "PTWIFI/I/000123")
        self.assertEqual(p.subscribe_topic(123), "PTWIFI/O/000123")

    def test_temperature_codec(self):
        self.assertEqual(p.temp_to_byte(21.5), 43)
        self.assertEqual(p.temp_from_byte(43), 21.5)
        with self.assertRaises(ValueError):
            p.temp_to_byte(200)

    def test_mode_payload(self):
        self.assertEqual(p.mode_payload(auto=False, off=False), b"\x00")
        self.assertEqual(p.mode_payload(auto=True, off=False), b"\x01")
        self.assertEqual(p.mode_payload(auto=False, off=True), b"\x04")


class StatusTests(unittest.TestCase):
    # 21.3 C room, 5.0 C external, program 2, auto, target 22.0, output on, early start
    PAYLOAD = bytes((21, 5, 0x03, 2, 0x01, 44, 0x40, 0x04, 0, 0x10))

    def test_standard_status(self):
        s = p.parse_therm_settings(self.PAYLOAD)
        self.assertAlmostEqual(s.temperature, 21.3)
        self.assertAlmostEqual(s.external_temperature, 5.0)
        self.assertEqual(s.target_temperature, 22.0)
        self.assertEqual(s.program_id, 2)
        self.assertTrue(s.auto)
        self.assertFalse(s.off)
        self.assertTrue(s.output_on)
        self.assertTrue(s.early_start)
        self.assertTrue(s.external_sensor_connected)

    def test_negative_temperature_and_off(self):
        data = bytearray(self.PAYLOAD)
        data[4] |= 0x80
        data[6] = 0x04
        s = p.parse_therm_settings(bytes(data))
        self.assertAlmostEqual(s.temperature, -21.3)
        self.assertTrue(s.off)
        self.assertFalse(s.output_on)

    def test_short_payload_and_wireless_variants_rejected(self):
        self.assertIsNone(p.parse_therm_settings(b"\x01\x02"))
        self.assertIsNone(p.parse_therm_settings(bytes((0xFF, 2)) + bytes(10)))


class SettingsTests(unittest.TestCase):
    def test_roundtrip_of_every_setting(self):
        samples = {"min_temp": 7.5, "max_temp": 30.0, "hysteresis": 0.4,
                   "temp_correction": -1.5, "summer_mode": True, "keyboard_lock": False}
        for key, value in samples.items():
            s = p.SETTINGS[key]
            self.assertEqual(s.decode(s.encode(value)[0]), value, key)

    def test_booleans_use_A_and_N(self):
        self.assertEqual(p.SETTINGS["summer_mode"].encode(True), b"A")
        self.assertEqual(p.SETTINGS["summer_mode"].encode(False), b"N")

    def test_set_keys_differ_from_get_keys_by_128(self):
        for s in p.SETTINGS.values():
            self.assertEqual(s.get[0] - 128, s.set[0], s.key)
            self.assertEqual(s.get[1], s.set[1], s.key)


def _program():
    days = {d: [(6 * 60, 21.0), (8 * 60 + 30, 18.0), (22 * 60, 17.0)] for d in p.DAYS}
    days["sunday"] = [(0, 19.5)]
    return p.Program(3, "Workdays", days)


class ProgramTests(unittest.TestCase):
    def test_payload_layout(self):
        raw = p.encode_program(_program())
        self.assertEqual(len(raw), 102)
        self.assertEqual(raw[0], 3)
        self.assertEqual((raw[1], raw[2]), (6 * 8, 42))  # 06:00, 21.0 C
        self.assertEqual(raw[3], 8 * 8 + 3)  # 08:30
        self.assertEqual(raw[85], 0)
        self.assertEqual(raw[86:94], b"Workdays")

    def test_roundtrip(self):
        prog = _program()
        back = p.parse_program(p.encode_program(prog))
        self.assertEqual(back.id, 3)
        self.assertEqual(back.name, "Workdays")
        self.assertEqual(back.normalized(), prog.normalized())

    def test_sunday_midnight_slot_kept(self):
        back = p.parse_program(p.encode_program(_program()))
        self.assertEqual(back.days["sunday"], [(0, 19.5)])

    def test_rejects_bad_input(self):
        bad = _program()
        bad.days["monday"] = [(5, 20.0)]  # not a 10 minute step
        with self.assertRaises(ValueError):
            p.encode_program(bad)
        bad.days["monday"] = [(i * 10, 20.0) for i in range(1, 8)]
        with self.assertRaises(ValueError):
            p.encode_program(bad)
        bad.id = 10
        with self.assertRaises(ValueError):
            p.encode_program(bad)

    def test_parse_rejects_wrong_length_or_type(self):
        self.assertIsNone(p.parse_program(bytes(50)))
        raw = bytearray(p.encode_program(_program()))
        raw[85] = 2
        self.assertIsNone(p.parse_program(bytes(raw)))

    def test_name_is_truncated_to_16_bytes(self):
        prog = _program()
        prog.name = "x" * 40
        self.assertEqual(p.parse_program(p.encode_program(prog)).name, "x" * 16)


class HolidayTests(unittest.TestCase):
    START = dt.datetime(2026, 12, 20, 8, 0)
    END = dt.datetime(2026, 12, 27, 18, 30)

    def test_encode_with_and_without_flag(self):
        with_flag = p.encode_holiday(self.START, self.END, 17.0, True)
        self.assertEqual(with_flag, bytes((26, 12, 20, 8, 0, 26, 12, 27, 18, 30, 34, 1)))
        self.assertEqual(len(p.encode_holiday(self.START, self.END, 17.0, None)), 11)

    def test_roundtrip(self):
        h = p.parse_holiday(p.encode_holiday(self.START, self.END, 17.0, True))
        self.assertEqual((h.start, h.end, h.temperature), (self.START, self.END, 17.0))
        self.assertTrue(h.planned)
        self.assertFalse(h.active)

    def test_legacy_device_has_no_flags(self):
        h = p.parse_holiday(p.encode_holiday(self.START, self.END, 17.0, None))
        self.assertIsNone(h.planned)

    def test_unset_start_and_short_payload(self):
        raw = bytes((255,) * 5) + bytes((26, 12, 27, 18, 30, 34, 0))
        self.assertIsNone(p.parse_holiday(raw).start)
        self.assertIsNone(p.parse_holiday(b"\x00" * 5))

    def test_end_must_follow_start(self):
        with self.assertRaises(ValueError):
            p.encode_holiday(self.END, self.START, 17.0, True)


if __name__ == "__main__":
    unittest.main()
