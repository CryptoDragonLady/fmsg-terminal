"""Tests for grouping only visible fmsg history into conversations."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fmsg_threads import group_threads, message_matches, search_threads


def msg(mid, parent=None, time=0, **fields):
    return {"id": mid, "pid": parent, "time": time, **fields}


class ThreadTests(unittest.TestCase):
    def test_groups_branches_including_shared_missing_parent(self):
        messages = [msg(20, 10, 3), msg(21, 10, 1), msg(30, None, 4), msg(22, 20, 2)]
        threads = group_threads(messages)
        self.assertEqual([t["root"] for t in threads], [30, 10])
        self.assertEqual([m["id"] for m in threads[1]["messages"]], [21, 22, 20])
        self.assertTrue(threads[1]["partial"])
        self.assertFalse(threads[0]["partial"])

    def test_complete_ancestry_and_cycles_have_stable_roots(self):
        messages = [msg(4, 3, 4), msg(1, 2, 1), msg(3, None, 2), msg(2, 1, 2)]
        threads = {t["root"]: t for t in group_threads(messages)}
        self.assertEqual(set(threads), {1, 3})
        self.assertTrue(threads[1]["partial"])
        self.assertFalse(threads[3]["partial"])
        self.assertEqual([m["id"] for m in threads[3]["messages"]], [3, 4])

    def test_duplicate_messages_and_bad_ids(self):
        sparse = msg(15, None, 2, **{"from": "@me@example.com"})
        richer = msg("15", None, 2, **{"from": "@me@example.com", "to": ["@other@example.com"]})
        invalid = [msg(None), msg(-1), msg(True), msg("3.5"), msg(4.5)]
        first = group_threads([sparse, richer, *invalid])
        second = group_threads([*invalid, richer, sparse])
        self.assertEqual(first, second)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["messages"], [richer])

    def test_equal_activity_uses_message_id_as_deterministic_tiebreaker(self):
        messages = [msg(1, None, 10), msg(3, None, 10), msg(2, None, 10)]
        self.assertEqual([x["root"] for x in group_threads(messages)], [3, 2, 1])
        self.assertEqual(group_threads(messages), group_threads(reversed(messages)))

    def test_empty_and_bad_times_do_not_break_grouping(self):
        self.assertEqual(group_threads([]), [])
        threads = group_threads([msg(2, 1, "bad"), msg(1, None, None), msg(3, None, float("nan"))])
        self.assertEqual({t["root"] for t in threads}, {1, 3})
        self.assertTrue(all(t["last_activity"] == 0 for t in threads))

    def test_bad_parent_is_not_mistaken_for_complete_ancestry(self):
        threads = group_threads([msg(7, "invalid", 10), msg(8, 0, 9), msg(9, None, 8, has_pid=True)])
        by_root = {t["root"]: t for t in threads}
        self.assertTrue(by_root[7]["partial"])
        self.assertFalse(by_root[8]["partial"])
        self.assertTrue(by_root[9]["partial"])

    def test_search_checks_metadata_added_recipients_and_cached_bodies(self):
        first = msg(1, **{"from": "@ALICE@example.com", "to": ["@bob@example.com"],
                          "topic": "Project", "add_to": [{"to": ["@Carol@example.com"]}]})
        second = msg(2, **{"from": "@dan@example.com"})
        bodies = {"1": "Full body contains Straße", 2: "unrelated"}
        for query in ("alice", "BOB", "proJECt", "carol", "STRASSE"):
            self.assertTrue(message_matches(first, query, bodies), query)
        threads = group_threads([first, second])
        self.assertEqual([t["root"] for t in search_threads(threads, "strasse", bodies)], [1])
        self.assertEqual(search_threads(threads, "does not occur", bodies), [])
        self.assertEqual(search_threads(threads, "", bodies), threads)
        self.assertFalse(message_matches(second, "carol", bodies))


if __name__ == "__main__":
    unittest.main()
