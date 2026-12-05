"""The rename types only into the rename field, never into the message box."""
import unittest
from unittest.mock import MagicMock, patch

import chatgpt as cg


class RenameTest(unittest.TestCase):
    def page(self, focus):
        page = MagicMock()
        page.evaluate.return_value = focus
        return page

    def test_types_into_the_rename_field(self):
        page = self.page({"tag": "INPUT", "editable": False, "id": ""})
        with patch.object(cg, "_menu_click"), patch.object(cg, "type_human") as typed, patch.object(cg.time, "sleep"):
            cg.rename_chat(page, "chat-id", "pine X")
        typed.assert_called_once_with(page, "pine X")
        page.keyboard.press.assert_any_call("Enter")

    def test_refuses_when_the_message_box_has_focus(self):
        page = self.page({"tag": "DIV", "editable": True, "id": "prompt-textarea"})
        with patch.object(cg, "_menu_click"), patch.object(cg, "type_human") as typed, patch.object(cg.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "rename field not focused"):
                cg.rename_chat(page, "chat-id", "pine X")
        typed.assert_not_called()
        page.keyboard.press.assert_called_once_with("Escape")

    def test_refuses_without_focus(self):
        page = self.page(None)
        with patch.object(cg, "_menu_click"), patch.object(cg, "type_human") as typed, patch.object(cg.time, "sleep"):
            with self.assertRaises(RuntimeError):
                cg.rename_chat(page, "chat-id", "pine X")
        typed.assert_not_called()


if __name__ == "__main__":
    unittest.main()
