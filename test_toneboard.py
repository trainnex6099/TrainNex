import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import discord
from summit_toneboard import Toneboard, ToneSource, TONES, GUILD_ID, EMPLOYEE_ROLE_ID


class ToneboardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.board = Toneboard()
        self.channel = MagicMock(spec=discord.VoiceChannel)
        self.channel.id = 11
        self.channel.name = 'Patrol'
        self.channel.permissions_for.return_value = SimpleNamespace(connect=True, speak=True)
        self.guild = SimpleNamespace(id=GUILD_ID, voice_client=None, me=SimpleNamespace(id=99, voice=None))
        self.member = SimpleNamespace(id=1, guild=self.guild, roles=[SimpleNamespace(id=EMPLOYEE_ROLE_ID)], voice=SimpleNamespace(channel=self.channel),bot=False)
        self.channel.members = [self.member]
        self.voice = MagicMock()
        self.voice.channel = self.channel
        self.voice.is_connected.return_value = True
        self.voice.is_playing.return_value = False
        async def connect(**kwargs):
            self.guild.voice_client = self.voice
            return self.voice
        self.channel.connect = AsyncMock(side_effect=connect)
        async def disconnect(**kwargs):
            self.guild.voice_client = None
            self.voice.is_connected.return_value = False
        self.voice.disconnect = AsyncMock(side_effect=disconnect)
        self.voice.play.side_effect = lambda *a,**k: setattr(self.voice.is_playing,'return_value',True)
        self.voice.stop.side_effect = lambda: setattr(self.voice.is_playing,'return_value',False)

    def command(self,action,**kwargs):
        return {'action':'toneboard.'+action,'expiresAt':int(time.time())+20,'sessionId':self.board.session_id,**kwargs}

    async def test_provided_assets_are_opus_frames(self):
        for key in TONES:
            source=ToneSource(key)
            self.assertTrue(source.is_opus())
            self.assertGreater(len(source.packets), 100)
            self.assertTrue(all(0<len(frame)<=1275 for frame in source.packets))
            for _ in source.packets:
                self.assertTrue(source.read())
            self.assertEqual(source.read(),b'')

    async def test_join_play_stop_leave_and_prevent_overlap(self):
        joined=await self.board.join(self.member)
        self.assertTrue(joined['connected'])
        self.channel.connect.assert_awaited_once()
        self.assertEqual((await self.board.join(self.member))['sessionId'],joined['sessionId'])
        result=await self.board.execute(self.command('play',tone='warning-beep'),self.member)
        self.assertEqual(result['playing'],'warning-beep')
        self.voice.play.assert_called_once()
        with self.assertRaises(ValueError):
            await self.board.execute(self.command('play',tone='shots-fired'),self.member)
        self.assertIsNone((await self.board.execute(self.command('stop'),self.member))['playing'])
        self.assertFalse((await self.board.execute(self.command('leave'),self.member))['connected'])
        self.voice.disconnect.assert_awaited_once()

    async def test_permissions_channel_and_stale_commands(self):
        self.member.roles=[]
        with self.assertRaises(PermissionError):
            await self.board.join(self.member)
        self.member.roles=[SimpleNamespace(id=EMPLOYEE_ROLE_ID)]
        await self.board.join(self.member)
        with self.assertRaises(ValueError):
            await self.board.execute(self.command('play',tone='shots-fired',expiresAt=int(time.time())-5),self.member)
        with self.assertRaises(ValueError):
            await self.board.execute(self.command('play',tone='shots-fired',sessionId='other'),self.member)
        other=MagicMock(spec=discord.VoiceChannel)
        other.id=12
        self.member.voice.channel=other
        with self.assertRaises(ValueError):
            await self.board.join(self.member)
        self.assertFalse((await self.board.execute(self.command('status'),self.member))['connected'])
        with self.assertRaises(ValueError):
            await self.board.execute(self.command('play',tone='shots-fired'),self.member)
        self.voice.play.assert_not_called()

    async def test_leave_when_call_empty(self):
        await self.board.join(self.member)
        self.channel.members=[]
        await self.board.voice_changed(self.member,SimpleNamespace(channel=self.channel),SimpleNamespace(channel=None))
        self.voice.disconnect.assert_awaited_once()
        self.assertIsNone(self.board.session_id)
