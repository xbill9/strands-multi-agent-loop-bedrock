"""Offline tests: the judge-verdict reader and the search-result formatter. No model, no network."""

import os
import sys
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agents")
)
from orchestrator import REMOTE_FAILURE, read_verdict
from researcher import format_pages


class Verdict(unittest.TestCase):
    def test_json(self):
        self.assertEqual(read_verdict('{"status":"pass","feedback":"ok"}'), "pass")
        self.assertEqual(
            read_verdict('Here: {"status": "fail", "feedback": "more"} done'), "fail"
        )

    def test_unreadable_is_fail(self):
        self.assertEqual(read_verdict("looks good to me"), "fail")

    def test_remote_failure_is_error(self):
        self.assertEqual(read_verdict(REMOTE_FAILURE), "error")


class Pages(unittest.TestCase):
    def test_order_and_sources(self):
        pages = [
            {"index": 2, "title": "B", "fullurl": "https://w/B", "extract": "bee"},
            {"index": 1, "title": "A", "fullurl": "https://w/A", "extract": "ay"},
        ]
        out = format_pages(pages)
        self.assertLess(out.index("## A"), out.index("## B"))
        self.assertTrue(out.endswith("Sources:\n- https://w/A\n- https://w/B"))

    def test_empty(self):
        self.assertIn("No Wikipedia articles matched", format_pages([]))


if __name__ == "__main__":
    unittest.main()
