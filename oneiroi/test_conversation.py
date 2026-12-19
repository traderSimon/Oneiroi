"""Keep intermediate events and stopped partial answers out of the public stream."""
import unittest

from conversation import LiveReply, PublicText, safe_thread


class ChatProtocol(unittest.TestCase):
    def test_only_active_public_item_can_supply_the_answer(self):
        live = LiveReply("dev")
        output = PublicText(live)
        final = dict(type="agentMessage", phase="final_answer", id="public")
        output.handle("item/started", dict(item=final))
        for kind in ("reasoning", "commandExecution", "fileChange", "mcpToolCall"):
            raw = dict(id=kind, type=kind, text="private", aggregatedOutput="private")
            output.handle("item/started", dict(item=raw))
            output.handle(f"item/{kind}/delta", dict(itemId=kind, delta="private"))
            output.handle("item/completed", dict(item=raw))
        output.handle("item/agentMessage/delta", dict(itemId="older", delta="private"))
        output.handle("item/completed", dict(item=dict(final, id="older", text="private")))
        self.assertEqual(live.read(-1)["text"], "")
        self.assertEqual(output.answer, "")
        output.handle("item/agentMessage/delta", dict(itemId="public", delta="前"))
        first = live.read(-1)
        output.handle("item/agentMessage/delta", dict(itemId="public", delta="后"))
        self.assertEqual(live.read(first["seq"], wait=0)["text"], "前后")
        self.assertEqual(output.answer, "")
        output.handle("item/completed", dict(item=dict(final, text="前后")))
        self.assertEqual(output.answer, "前后")
        live.finish()
        live.update("迟到", "private")
        self.assertTrue(live.read(-1)["done"])
        self.assertEqual(live.read(-1)["text"], "")

    def test_fail_closed_if_session_has_network_persistence_or_another_profile(self):
        reply = dict(approvalPolicy="never", sandbox=dict(type="readOnly", networkAccess=False),
                     thread=dict(id="t", ephemeral=True), activePermissionProfile=dict(id="profile"))
        self.assertTrue(safe_thread(reply, "profile"))
        for change in (dict(sandbox=dict(type="readOnly", networkAccess=True)),
                       dict(thread=dict(id="t", ephemeral=False)), dict(activePermissionProfile=None),
                       dict(activePermissionProfile=dict(id="foreign")), dict(instructionSources=["AGENTS.md"])):
            self.assertFalse(safe_thread({**reply, **change}, "profile"))
