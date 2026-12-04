"""Offline tests for alias_reaches(). cf() is replaced by a fake: no Cloudflare calls, read-only only.

Run: python3 -m unittest discover -s tests -v
"""
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

HL = Path(__file__).resolve().parent.parent / "hl"
_loader = importlib.machinery.SourceFileLoader("hl", str(HL))
_spec = importlib.util.spec_from_loader("hl", _loader)
hl = importlib.util.module_from_spec(_spec)
_loader.exec_module(hl)

TARGET = "11111111-2222-3333-4444-555555555555.cfargotunnel.com"
RECORD = {"type": "CNAME", "content": "apps.example.org", "proxied": True}


class FakeCF:
    """Answers `zones list` and `dns records list` from fixed values; refuses anything else."""

    def __init__(self, zones, found):
        self.zones, self.found, self.calls = zones, found, []

    def __call__(self, *args, body=None, mutating=False):
        self.calls.append(args)
        if mutating or body is not None:
            raise AssertionError(f"write call attempted: {args}")
        if args[:2] == ("zones", "list"):
            return self.zones
        if args[:3] == ("dns", "records", "list"):
            return self.found
        raise AssertionError(f"unexpected cf call: {args}")


class AliasReachesTest(unittest.TestCase):
    def run_with(self, zones, found, record=RECORD):
        fake = FakeCF(zones, found)
        orig = hl.cf
        hl.cf = fake
        try:
            return hl.alias_reaches(record, TARGET), fake
        finally:
            hl.cf = orig

    def test_good_alias(self):
        ok, fake = self.run_with([{"id": "zone123"}], [{"type": "CNAME", "content": TARGET, "proxied": True}])
        self.assertTrue(ok)
        self.assertEqual(fake.calls[-1], ("dns", "records", "list", "-z", "zone123", "--name", "apps.example.org"))

    def test_no_alias(self):
        # the alias points elsewhere
        ok, _ = self.run_with([{"id": "z"}], [{"type": "CNAME", "content": "other.cfargotunnel.com", "proxied": True}])
        self.assertFalse(ok)
        # the alias exists but is not proxied
        ok, _ = self.run_with([{"id": "z"}], [{"type": "CNAME", "content": TARGET, "proxied": False}])
        self.assertFalse(ok)
        # no zone for the alias at all
        ok, _ = self.run_with([], [])
        self.assertFalse(ok)
        # the record itself is not a proxied CNAME: no lookup is made
        ok, fake = self.run_with([{"id": "z"}], [], record={"type": "A", "content": "1.2.3.4", "proxied": True})
        self.assertFalse(ok)
        self.assertEqual(fake.calls, [])

    def test_non_json_string(self):
        for zones, found in [("not json", []), ([{"id": "z"}], "not json"), ("<html>", "<html>")]:
            with self.subTest(zones=zones, found=found):
                self.assertFalse(self.run_with(zones, found)[0])

    def test_dict_instead_of_list(self):
        for zones, found in [({"id": "z"}, []), ([{"id": "z"}], {"type": "CNAME", "content": TARGET, "proxied": True}),
                             ({"result": [{"id": "z"}]}, [])]:
            with self.subTest(zones=zones, found=found):
                self.assertFalse(self.run_with(zones, found)[0])

    def test_items_not_dicts(self):
        cases = [
            (["z"], []),
            ([None], []),
            ([["id", "z"]], []),
            ([{"id": None}], []),
            ([{"id": 123}], []),
            ([{"id": "z"}], ["CNAME", TARGET]),
            ([{"id": "z"}], [None, 42]),
        ]
        for zones, found in cases:
            with self.subTest(zones=zones, found=found):
                self.assertFalse(self.run_with(zones, found)[0])

    def test_non_dict_items_do_not_hide_a_good_one(self):
        ok, _ = self.run_with([{"id": "z"}], ["junk", {"type": "CNAME", "content": TARGET, "proxied": True}])
        self.assertTrue(ok)

    def test_bad_record_shape(self):
        for record in ["CNAME", None, {"type": "CNAME", "content": 5, "proxied": True}]:
            with self.subTest(record=record):
                self.assertFalse(self.run_with([{"id": "z"}], [], record=record)[0])

    def test_cf_error_returns_false(self):
        def boom(*a, **k):
            raise hl.HLError("no access")
        orig = hl.cf
        hl.cf = boom
        try:
            self.assertFalse(hl.alias_reaches(RECORD, TARGET))
        finally:
            hl.cf = orig


class EnsureDnsFallbackTest(unittest.TestCase):
    """A malformed lookup must keep the normal 'already exists ... use --force' error, not a traceback."""

    def test_old_error_kept(self):
        cfg = {"cloudflare": {"zone_id": "home"}}
        existing = [{"id": "r1", "type": "CNAME", "content": "apps.example.org", "proxied": True}]

        def fake(*args, body=None, mutating=False):
            if mutating or body is not None:
                raise AssertionError("write call attempted")
            if args[:3] == ("dns", "records", "list") and "home" in args:
                return existing
            return "garbage"
        orig = hl.cf
        hl.cf = fake
        try:
            with self.assertRaisesRegex(hl.HLError, r"already exists .*use --force"):
                hl.ensure_dns(cfg, "app.example.net", "11111111-2222-3333-4444-555555555555")
        finally:
            hl.cf = orig


if __name__ == "__main__":
    unittest.main()
