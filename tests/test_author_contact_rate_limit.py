import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_addiction_auto_settlement import _load_plugin_main


class _Event:
    def __init__(self, uid: str, text: str):
        self.uid = uid
        self.message_str = text

    def get_sender_id(self):
        return self.uid

    def get_group_id(self):
        return ""

    def get_platform_id(self):
        return "test-platform"

    def plain_result(self, text):
        return str(text)


class AuthorContactRateLimitTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = _load_plugin_main()

    async def asyncSetUp(self):
        self.plugin = self.main.ZhutianPlugin.__new__(self.main.ZhutianPlugin)
        self.plugin.config = {"AUTHOR_CONTACT_ID": "author-account"}
        self.plugin._allowed = lambda _event: True
        self.plugin._stats = lambda _doc: SimpleNamespace()
        self.plugin._help_groups = lambda: []
        self.plugin._era_note = lambda _state: ""
        self.plugin._era_state = AsyncMock(return_value={})
        self.plugin.content = SimpleNamespace(table=lambda _path: [])
        self.plugin._push_to_user = AsyncMock(return_value=True)
        self.docs = {
            uid: self.main.PlayerDoc(uid=uid, name=f"道友-{uid}", ext={})
            for uid in ("player-one", "player-two")
        }
        self.plugin._require_player = AsyncMock()
        self.plugin.db = SimpleNamespace(
            get_daily_task=AsyncMock(return_value=None),
            save_player=AsyncMock(),
        )

        @asynccontextmanager
        async def transaction():
            yield

        self.plugin.db.transaction = transaction
        self.plugin._pl_lock = self._player_lock
        async def smart(event, text, _title):
            yield event.plain_result(text)

        self.plugin._smart = smart

    @asynccontextmanager
    async def _player_lock(self, _uid):
        yield

    async def _send(self, uid: str, when: float):
        event = _Event(uid, "#传音给作者 测试传音")
        self.plugin._require_player.return_value = (self.docs[uid], None)
        result = []
        with patch.object(self.main.time, "time", return_value=when):
            async for item in self.plugin.handle_extras(event):
                result.append(item)
        return "\n".join(result)

    async def test_successful_author_messages_are_limited_per_player(self):
        first = await self._send("player-one", 1_000.0)
        self.assertIn("已通过机器人私聊发送给作者", first)
        self.assertEqual(self.plugin._push_to_user.await_count, 1)

        limited = await self._send("player-one", 1_020.0)
        self.assertIn("秒后", limited)
        self.assertEqual(self.plugin._push_to_user.await_count, 1)

        other_player = await self._send("player-two", 1_020.0)
        self.assertIn("已通过机器人私聊发送给作者", other_player)
        self.assertEqual(self.plugin._push_to_user.await_count, 2)

        after_cooldown = await self._send("player-one", 1_061.0)
        self.assertIn("已通过机器人私聊发送给作者", after_cooldown)
        self.assertEqual(self.plugin._push_to_user.await_count, 3)


if __name__ == "__main__":
    unittest.main()
