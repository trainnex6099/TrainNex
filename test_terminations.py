import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from summit_terminations import deliver, GUILD_ID, HIGHRANK_ID, EMPLOYEE_ID


class TerminationTests(unittest.IsolatedAsyncioTestCase):
    def setup_case(self, style='embed', actor_role=HIGHRANK_ID, target_role=EMPLOYEE_ID):
        issuer = SimpleNamespace(id=123, roles=[SimpleNamespace(id=actor_role)])
        target = SimpleNamespace(id=456, roles=[SimpleNamespace(id=target_role)], bot=False,
                                 send=AsyncMock(return_value=SimpleNamespace(id=789)))
        guild = SimpleNamespace(fetch_member=AsyncMock(side_effect=[issuer, target]))
        bot = SimpleNamespace(get_guild=lambda guild_id: guild if guild_id==GUILD_ID else None)
        action = {'guildId':str(GUILD_ID), 'targetId':'456', 'reportId':'fixture',
                  'message': {'style':style,'title':'Notice','body':'Example roleplay termination','footer':'WCSO','color':'#9c2626'}}
        return bot, target, action

    async def test_both_notice_styles(self):
        for style in ('embed','container'):
            bot, target, action = self.setup_case(style)
            result = await deliver(bot, action, '123')
            self.assertEqual(result['messageId'], '789')
            target.send.assert_awaited_once()
            self.assertIn('embed' if style=='embed' else 'view', target.send.call_args.kwargs)
            self.assertFalse(target.send.call_args.kwargs['allowed_mentions'].everyone)

    async def test_role_and_employee_checks(self):
        bot, target, action = self.setup_case(actor_role=1516469157795860622)
        with self.assertRaises(PermissionError):
            await deliver(bot, action, '123')
        target.send.assert_not_awaited()
        bot, target, action = self.setup_case(target_role=1)
        with self.assertRaises(ValueError):
            await deliver(bot, action, '123')
        target.send.assert_not_awaited()

    async def test_other_guild_denied(self):
        bot, target, action = self.setup_case()
        action['guildId']='99'
        with self.assertRaises(PermissionError):
            await deliver(bot, action, '123')
        target.send.assert_not_awaited()
