"""Regression coverage for tracking tasks independently of sidebar pins."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bot


class OrchestrationTest(unittest.TestCase):
    def setUp(self):
        runtime = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(bot, "STATE_FILE", runtime / "state.json"))
        self.enterContext(patch.object(bot, "MODE_FILE", runtime / "mode.json"))
        self.enterContext(patch.object(bot, "log"))
        self.enterContext(patch.object(bot.time, "sleep"))
        self.pinned = self.enterContext(patch.object(bot.cg, "pinned", return_value=[]))
        self.create = self.enterContext(patch.object(bot.cg, "create_chat", return_value=("new-id", {})))
        self.enterContext(patch.object(bot.cg, "row_title", return_value="Task 1"))
        self.enterContext(patch.object(bot.cg, "rename_chat"))
        self.pin = self.enterContext(patch.object(bot.cg, "pin_chat"))
        self.unpin = self.enterContext(patch.object(bot.cg, "unpin_chat"))
        self.is_pinned = self.enterContext(patch.object(bot.cg, "is_pinned", return_value=True))
        self.ctx = SimpleNamespace(pages=[object()])
        self.worker = bot.Bot(self.ctx, False, None)

    def new_task(self):
        return self.worker.run_command({
            "kind": "new_chat", "title": "Task 1", "prompt": "Complete the assigned research.",
            "pin": True,  # Earlier MCP clients always send this.
        })

    def test_manual_task_survives_restart_without_pins(self):
        result = self.new_task()
        self.assertEqual(result["status"], "done")
        self.assertFalse(result["pinned"])
        self.pin.assert_not_called()
        self.assertIn("new-id", self.worker.chats)
        restarted = bot.Bot(self.ctx, False, None)
        restarted.refresh_chats()
        self.assertEqual(restarted.chats["new-id"].title, "Task 1")
        self.assertEqual(restarted.mode_of(restarted.chats["new-id"]), "manual")

    def test_auto_task_remains_discoverable_through_pins(self):
        bot.MODE_FILE.write_text('{"default": "auto"}')
        self.assertTrue(self.new_task()["pinned"])
        self.pin.assert_called_once_with(self.worker.page, "new-id")
        restarted = bot.Bot(self.ctx, False, None)
        self.pinned.return_value = [{"id": "new-id", "title": "Task 1"}]
        restarted.refresh_chats()
        self.assertIn("new-id", restarted.chats)
        self.pinned.return_value = []
        restarted.refresh_chats()
        self.assertNotIn("new-id", restarted.chats)

    def test_manual_handoff_keeps_mode_when_global_default_is_auto(self):
        self.new_task()
        bot.MODE_FILE.write_text('{"default": "auto", "chats": {"Task 1": "manual"}}')
        source = self.worker.chats["new-id"]
        self.create.return_value = ("successor", {})
        with patch.object(bot.cg, "extract_prompt", return_value="Detailed research prompt. " * 10), \
             patch.object(bot.cg, "row_title", return_value="Task 2"):
            self.worker.handoff(source)
        self.pin.assert_not_called()
        self.unpin.assert_not_called()
        restarted = bot.Bot(self.ctx, False, None)
        restarted.refresh_chats()
        self.assertNotIn(source.id, restarted.chats)
        self.assertEqual(restarted.mode_of(restarted.chats["successor"]), "manual")


if __name__ == "__main__":
    unittest.main()
