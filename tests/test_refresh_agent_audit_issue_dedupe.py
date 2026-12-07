import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/refresh-agent-audit.yml"


class RefreshAgentAuditIssueDedupeTests(unittest.TestCase):
    """The PR-blocked fallback must not open a new issue on every run (#203 AC5)."""

    def setUp(self) -> None:
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_fallback_issue_title_is_stable(self):
        self.assertIn('issue_title="Agent audit refresh branch requires review"', self.text)
        self.assertNotIn("requires review (${GITHUB_RUN_ID})", self.text)

    def test_existing_open_issue_is_searched_before_create(self):
        search = self.text.find("gh issue list")
        comment = self.text.find("gh issue comment")
        create = self.text.find("gh issue create")
        self.assertNotEqual(search, -1)
        self.assertNotEqual(comment, -1)
        self.assertNotEqual(create, -1)
        self.assertLess(search, create)
        self.assertLess(comment, create)
        self.assertIn("--state open", self.text)


if __name__ == "__main__":
    unittest.main()
