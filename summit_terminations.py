"""Private, role-verified termination notice delivery for WCSO roleplay."""
from __future__ import annotations

import discord

GUILD_ID = 1516305981078900756
HIGHRANK_ID = 1526692828946763886
EMPLOYEE_ID = 1516647746025558017


async def deliver(bot, action, actor_id):
    if str(action.get('guildId')) != str(GUILD_ID):
        raise PermissionError('Termination notices are restricted to WCSO.')
    guild = bot.get_guild(GUILD_ID)
    if guild is None:
        raise ValueError('Summit is not connected to WCSO.')
    try:
        issuer = await guild.fetch_member(int(actor_id))
        target = await guild.fetch_member(int(action['targetId']))
    except (discord.NotFound, ValueError, KeyError):
        raise ValueError('The issuer or recipient is no longer a WCSO member.')
    if HIGHRANK_ID not in {role.id for role in issuer.roles}:
        raise PermissionError('The issuing member no longer has the WCSO Highrank role.')
    if target.id == issuer.id or target.bot or EMPLOYEE_ID not in {role.id for role in target.roles}:
        raise ValueError('The recipient must be another current WCSO employee.')
    return await send_notice(target, action)


async def send_notice(target, action):
    payload = action.get('message', {})
    title, body, footer = (payload.get(key, '') for key in ('title', 'body', 'footer'))
    style = payload.get('style')
    try:
        color = int(payload['color'].removeprefix('#'), 16)
    except (ValueError, KeyError, AttributeError):
        raise ValueError('Invalid termination notice color.')
    if (style not in ('embed', 'container') or not all(isinstance(v, str) for v in (title, body, footer))
            or not title or not body or len(title) > 256 or len(body) > 3900 or len(footer) > 500
            or len(title) + len(body) + len(footer) > 5800 or not 0 <= color <= 0xffffff):
        raise ValueError('The termination notice template is invalid.')
    try:
        if style == 'embed':
            embed = discord.Embed(title=title, description=body, color=color)
            if footer:
                embed.set_footer(text=footer)
            message = await target.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        else:
            view = discord.ui.LayoutView(timeout=None)
            parts = [discord.ui.TextDisplay('## ' + title), discord.ui.Separator(), discord.ui.TextDisplay(body)]
            if footer:
                parts.extend([discord.ui.Separator(), discord.ui.TextDisplay('-# ' + footer)])
            view.add_item(discord.ui.Container(*parts, accent_colour=discord.Colour(color)))
            message = await target.send(view=view, allowed_mentions=discord.AllowedMentions.none())
    except discord.Forbidden:
        raise ValueError('The recipient has blocked direct messages or Summit cannot message them.')
    except discord.HTTPException:
        raise ValueError('Discord did not confirm delivery. Check the recipient before trying again.')
    return {'delivered': True, 'messageId': str(message.id), 'reportId': action['reportId']}
