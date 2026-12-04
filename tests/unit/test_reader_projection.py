"""Regression checks for equivalent Gemini extraction formats."""

import unittest

from app.llm.reader import parse_reader_output


class ReaderProjectionTests(unittest.TestCase):
    def test_dated_tranches_and_restricted_route_are_kept(self):
        parsed = parse_reader_output({"messages": [{
            "id": 1, "sender": "Dispatch", "sender_category": "official", "kind": "fact",
            "facts": [
                {"key": "fund", "subject": "food", "value": 12000},
                {"key": "release_date", "subject": "food", "value": "2026-07-01"},
                {"key": "fund", "subject": "food", "value": 23000},
                {"key": "release_date", "subject": "food", "value": "2026-07-04"},
            ],
            "constraints": [
                {"type": "require", "scope": "route.allowed_vehicles", "subject": "School", "value": ["pickup"]},
            ],
        }]})
        facts = parsed.messages[0].facts
        self.assertEqual([fact.value for fact in facts if fact.key == "fund"], [
            {"amount": 12000, "release_date": "2026-07-01"},
            {"amount": 23000, "release_date": "2026-07-04"},
        ])
        self.assertEqual([(fact.subject, fact.value) for fact in facts if fact.key == "route.allowed_vehicles"],
                         [("School", ["pickup"])])
