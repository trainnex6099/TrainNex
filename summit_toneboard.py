"""WCSO voice toneboard; Discord is the sole audio executor."""
import asyncio
import logging
import secrets
import struct
import time
from pathlib import Path

import discord

GUILD_ID = 1516305981078900756
EMPLOYEE_ROLE_ID = 1516647746025558017
PORTAL_URL = 'https://wcsoroleplayportal.com/?section=employee'
TONES = {
    'warning-beep': ('Warning beep / Sound off', 'warning-beep.opuspack'),
    'shots-fired': ('Shots fired dispatch', 'shots-fired.opuspack'),
}
ASSET_DIR = Path(__file__).resolve().parent / 'assets' / 'tones'
log = logging.getLogger(__name__)


class ToneSource(discord.AudioSource):
    """A bounded stream of pre-encoded 20 ms, 48 kHz stereo Opus packets."""
    def __init__(self, tone):
        if tone not in TONES:
            raise ValueError('Unknown tone')
        data = (ASSET_DIR / TONES[tone][1]).read_bytes()
        self.packets = []
        cursor = 0
        while cursor < len(data):
            if cursor + 2 > len(data):
                raise ValueError('Invalid tone asset')
            length = struct.unpack_from('>H', data, cursor)[0]
            cursor += 2
            if not 0 < length <= 1275 or cursor + length > len(data):
                raise ValueError('Invalid tone asset')
            self.packets.append(data[cursor:cursor + length])
            cursor += length
        if not self.packets or len(self.packets) > 1500:
            raise ValueError('Invalid tone duration')
        self.frames = iter(self.packets)

    def read(self):
        return next(self.frames, b'')

    def is_opus(self):
        return True


class Toneboard:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.session_id = None
        self.channel_id = None
        self.active_tone = None
        self.generation = 0
        self.last_play = 0.0

    @staticmethod
    def require_employee(member):
        if member.guild.id != GUILD_ID or not any(role.id == EMPLOYEE_ROLE_ID for role in member.roles):
            raise PermissionError('WCSO employee role required.')

    def clear(self):
        self.session_id = self.channel_id = self.active_tone = None
        self.generation += 1

    def connection(self, guild):
        voice = guild.voice_client
        if (self.session_id and voice and voice.is_connected() and
                getattr(voice.channel, 'id', None) == self.channel_id):
            return voice
        if self.session_id:
            self.clear()
        return None

    @staticmethod
    def member_channel(member):
        return getattr(getattr(member, 'voice', None), 'channel', None)

    async def join(self, member):
        self.require_employee(member)
        async with self.lock:
            channel = self.member_channel(member)
            if not isinstance(channel, discord.VoiceChannel):
                raise ValueError('Join a WCSO voice channel first.')
            guild = member.guild
            current = self.connection(guild)
            if current:
                if current.channel.id != channel.id:
                    raise ValueError('Summit already has a toneboard in another call.')
                return self.status(member)
            if guild.voice_client:
                raise ValueError('Summit already has another voice connection. Try again after it disconnects.')
            permissions = channel.permissions_for(guild.me)
            if not permissions.connect or not permissions.speak:
                raise ValueError('Summit needs Connect and Speak permissions in your voice channel.')
            try:
                voice = await channel.connect(timeout=15.0, reconnect=False, self_deaf=True)
            except (discord.DiscordException, asyncio.TimeoutError, RuntimeError):
                if guild.voice_client:
                    await guild.voice_client.disconnect(force=True)
                raise ValueError('Could not join voice. Check Summit voice permissions and try again.') from None
            if not voice.is_connected() or getattr(self.member_channel(member), 'id', None) != channel.id:
                await voice.disconnect(force=True)
                raise ValueError('Your voice channel changed while Summit was connecting. Run /toneboard again.')
            self.channel_id = channel.id
            self.session_id = secrets.token_hex(16)
            self.active_tone = None
            self.last_play = 0.0
            return self.status(member)

    def status(self, member):
        voice = self.connection(member.guild)
        if not voice or getattr(self.member_channel(member), 'id', None) != self.channel_id:
            return {'connected': False, 'message': 'Join your voice channel and run /toneboard in Discord.'}
        playing = voice.is_playing()
        return {'connected': True, 'sessionId': self.session_id, 'channel': voice.channel.name,
                'playing': self.active_tone if playing else None}

    async def execute(self, action, member):
        self.require_employee(member)
        expires = action.get('expiresAt')
        # Never broadcast an old tone after an outage or replay.
        if not isinstance(expires, int) or not time.time() <= expires <= time.time() + 45:
            raise ValueError('Toneboard request expired. Refresh and try again.')
        async with self.lock:
            if time.time() > expires:
                raise ValueError('Toneboard request expired.')
            name = action.get('action')
            if name == 'toneboard.status':
                return self.status(member)
            current = self.status(member)
            if not current['connected'] or current['sessionId'] != action.get('sessionId'):
                raise ValueError('Join Summit in the same voice channel and refresh the toneboard.')
            voice = self.connection(member.guild)
            if name == 'toneboard.play':
                key = action.get('tone')
                if key not in TONES:
                    raise ValueError('Select a configured tone.')
                if voice.is_playing():
                    raise ValueError('A tone is already playing. Wait or stop it first.')
                if time.monotonic() - self.last_play < 1.0:
                    raise ValueError('Wait a moment before playing another tone.')
                permissions = voice.channel.permissions_for(member.guild.me)
                if not permissions.speak or getattr(getattr(member.guild.me,'voice',None),'mute',False):
                    raise ValueError('Summit cannot speak in this voice channel.')
                source = ToneSource(key)
                self.generation += 1
                generation = self.generation
                self.active_tone = key
                loop = asyncio.get_running_loop()

                def finished(error):
                    def complete():
                        if generation == self.generation:
                            self.active_tone = None
                        if error:
                            log.warning('Tone playback failed: %s', type(error).__name__)
                    loop.call_soon_threadsafe(complete)

                try:
                    voice.play(source, after=finished)
                except (discord.DiscordException, RuntimeError):
                    self.active_tone = None
                    raise ValueError('Summit could not start audio. Rejoin voice and try again.') from None
                self.last_play = time.monotonic()
                return {**current, 'playing': key, 'message': 'Started ' + TONES[key][0] + '.'}
            if name == 'toneboard.stop':
                voice.stop()
                self.generation += 1
                self.active_tone = None
                return {**current, 'playing': None, 'message': 'Playback stopped.'}
            if name == 'toneboard.leave':
                voice.stop()
                await voice.disconnect(force=True)
                self.clear()
                return {'connected': False, 'message': 'Summit left the voice channel.'}
            raise ValueError('Unknown toneboard action.')

    async def voice_changed(self, member, before, after):
        if member.guild.id != GUILD_ID or not self.session_id:
            return
        if getattr(before.channel, 'id', None) != self.channel_id and member.id != member.guild.me.id:
            return
        async with self.lock:
            voice = self.connection(member.guild)
            if voice and not any(not m.bot for m in voice.channel.members):
                voice.stop()
                await voice.disconnect(force=True)
                self.clear()
