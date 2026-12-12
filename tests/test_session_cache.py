"""Reuse credential variants within a session without changing decisions when the cache budget is reached."""
import base64
import unittest
from unittest.mock import patch

from agent_immunity.core import taint_tracker as tracker
from tests.support import DATA


class SessionCacheTests(unittest.TestCase):
    def test_incremental_reuse_and_clear(self):
        first, second = DATA["bare_value"], DATA["second_secret"]
        session = tracker.TaintTracker(max_secrets=2)
        other = tracker.TaintTracker()
        with patch.object(tracker, "secret_variants", wraps=tracker.secret_variants) as build:
            session.observe("source", {"password": first})
            self.assertFalse(session.contains_sensitive({"msg": "public"}))
            session.observe("source", {"password": first})
            self.assertTrue(session.contains_sensitive({"msg": first[::-1]}))
            self.assertEqual(build.call_count, 1)
            session.observe("source", {"secret": second})
            self.assertTrue(session.contains_sensitive({"msg": second[::-1]}))
            self.assertEqual(build.call_count, 2)
            with self.assertRaises(tracker.TrackingLimit):
                session.observe("source", {"password": DATA["secret"]})
            self.assertTrue(session.contains_sensitive({"msg": first}))
            self.assertFalse(other.contains_sensitive({"msg": first}))
            session.clear()
            self.assertFalse(session._variant_cache)
            self.assertEqual(session._cached_bytes, 0)
            session.observe("source", {"password": first})
            self.assertFalse(session.contains_sensitive({"msg": second}))
            self.assertEqual(build.call_count, 3)

    def test_full_cache_cannot_hide_new_secrets_or_evict_old_ones(self):
        first, second = DATA["bare_value"], DATA["second_secret"] + "测试"
        session = tracker.TaintTracker()
        session.observe("source", {"password": first})
        self.assertTrue(session.contains_sensitive({"msg": first}))
        used = session._cached_bytes
        self.assertGreater(used, 0)
        with patch.object(tracker, "MAX_CACHED_VARIANT_BYTES", used):
            session.observe("source", {"secret": second})
            for value in (second, first, second):
                encoded = base64.b64encode(value.encode()).decode()
                self.assertTrue(session.contains_sensitive({"msg": encoded}))
                self.assertTrue(session.contains_sensitive({"msg": value[::-1]}))
            self.assertFalse(session.contains_sensitive({"msg": "public"}))
            self.assertEqual(session._cached_bytes, used)
            self.assertEqual(set(session._variant_cache), {first})

    def test_short_value_still_matches_long_encoding_only(self):
        session = tracker.TaintTracker()
        session.observe("source", {"password": "abcd"})
        self.assertTrue(session.contains_sensitive({"msg": "61626364"}))
        self.assertFalse(session.contains_sensitive({"msg": "dcba"}))
        self.assertTrue(session.contains_sensitive({"msg": "abcd"}))
