"""Execute narrowly scoped WCSO personnel requests using current Discord membership."""
import discord
import summit_terminations

GUILD = 1516305981078900756
MEMBER = 1516880569122947152
EMPLOYEE = 1516647746025558017
COMMAND = 1516469157795860622
HIGHRANK = 1526692828946763886
IA = 1516461975239004340
RANKS = {1516311647315034142,1532306116866736198,1516307929463001089,1516598265121083403,
         1516312212321472582,1516312587221074042,1519182891777654924,1519182206180921486,
         1516450528811421797,1516451219340656720,1516452367535444199,1516452951030239365,
         1516454159002501211,1516306764172230690}
PROTECTED = {HIGHRANK,COMMAND,1516452367535444199,1516452951030239365,1516454159002501211,1516306764172230690}


def role_ids(member):
    return {r.id for r in member.roles}


def configured(workflow):
    ranks = workflow['ranks']
    return ({int(r['id']) for r in ranks} |
            {int(i) for r in ranks for i in r['additionalRoleIds']} |
            {int(i) for i in workflow['baseRoleIds']} |
            {int(c['id']) for c in workflow['certifications']})


def permitted_role(role, bot_member, owner):
    if role.managed or role.is_default() or role >= bot_member.top_role:
        raise PermissionError(f'Summit cannot manage the configured role {role.name}. Check its role position.')
    if not owner and any(getattr(role.permissions, p, False) for p in
                         ('administrator','manage_guild','manage_roles','manage_channels','manage_webhooks','ban_members','kick_members','moderate_members')):
        raise PermissionError(f'The role {role.name} has elevated permissions; only the portal owner can manage it.')


async def execute(bot, api, action, actor_id):
    if str(action.get('guildId')) != str(GUILD):
        raise PermissionError('Personnel commands are restricted to WCSO.')
    guild = bot.get_guild(GUILD)
    if not guild or not guild.me:
        raise ValueError('Summit is not connected to WCSO.')
    try:
        actor = await guild.fetch_member(int(actor_id))
        target = await guild.fetch_member(int(action['targetId']))
    except (discord.NotFound, ValueError, KeyError):
        raise ValueError('The issuer or recipient is no longer a WCSO member.')
    data = await api.get('/api/summit/personnel-config')
    settings = data['settings']
    issuer_is_owner = str(actor.id) == data.get('ownerId')
    current = role_ids(target)
    if target.bot or target.id == guild.owner_id or target.top_role >= guild.me.top_role:
        raise PermissionError('Summit cannot edit this member because of Discord role hierarchy.')
    # Terminations are always authorized by the current Highrank role, not a delegated editor.
    terminating = action.get('action') == 'termination.strip'
    if terminating:
        if HIGHRANK not in role_ids(actor) or actor.id == target.id or EMPLOYEE not in current:
            raise PermissionError('Only a current WCSO Highrank member can terminate another employee.')
        remove = RANKS | {EMPLOYEE, COMMAND, HIGHRANK, IA} | {int(i) for i in settings['extraTerminationRoleIds']}
        for workflow in settings['workflows'].values():
            remove |= configured(workflow)
        remove.discard(MEMBER)
        add = set()
        nickname = None
    else:
        if settings['revision'] != action.get('configRevision'):
            raise ValueError('Personnel settings changed; review and resubmit the request.')
        scope = action.get('scope')
        workflow = settings['workflows'].get(scope)
        if not workflow:
            raise ValueError('Invalid personnel workflow.')
        if not issuer_is_owner:
            actor_roles = role_ids(actor)
            editor_roles = {int(i) for i in workflow.get('editorRoleIds', [])}
            authorized = str(actor.id) in workflow['editors'] or bool(actor_roles & editor_roles)
            if EMPLOYEE not in actor_roles or not authorized or actor.id == target.id:
                raise PermissionError('You are not a current authorized personnel editor.')
            if current & PROTECTED or target.guild_permissions.administrator:
                raise PermissionError('Only the portal owner can manage protected personnel.')
        if scope != 'fto' and EMPLOYEE not in current:
            raise ValueError('Link this employee in FTO first.')
        rank = next((r for r in workflow['ranks'] if r['id'] == action.get('rankId')), None)
        if not rank:
            raise ValueError('Rank is no longer configured.')
        chosen = {int(i) for i in action.get('certificationIds', [])}
        allowed = {int(c['id']) for c in workflow['certifications']}
        if not chosen <= allowed:
            raise PermissionError('A certification is not approved for this workflow.')
        remove = {int(r['id']) for r in workflow['ranks']} | {int(i) for r in workflow['ranks'] for i in r['additionalRoleIds']}
        add = {int(rank['id'])} | {int(i) for i in rank['additionalRoleIds']} | {int(i) for i in workflow['baseRoleIds']}
        if scope == 'fto':
            remove |= RANKS
            add.add(EMPLOYEE)
            if not issuer_is_owner and add & PROTECTED:
                raise PermissionError('Only the portal owner can grant protected leadership roles.')
        if action.get('updateCertifications') is True:
            remove |= allowed
            add |= chosen
        if MEMBER in add or MEMBER in remove:
            raise PermissionError('Ordinary membership must not be changed.')
        nickname = action.get('nickname') if scope == 'fto' else None
        if scope == 'fto' and (not isinstance(nickname, str) or not 1 <= len(nickname) <= 32):
            raise ValueError('The requested nickname must have at most 32 characters.')
    removed = (current & remove) - add
    added = add - current
    for id_ in (removed | add):
        role = guild.get_role(id_)
        if not role:
            raise ValueError('A configured role no longer exists. Refresh Summit settings.')
        permitted_role(role, guild.me, issuer_is_owner or terminating)
    final_ids = (current - removed) | added
    # Preserve all other roles, including the ordinary WCSO Member role.
    roles = [r for r in target.roles if r.id in final_ids and not r.is_default()]
    roles.extend(guild.get_role(i) for i in added)
    kwargs = {'roles': roles, 'reason': f'WCSO roleplay personnel action by {actor.id}'}
    if nickname is not None:
        kwargs['nick'] = nickname
    try:
        await target.edit(**kwargs)
    except discord.HTTPException:
        raise ValueError('Discord rejected the role or nickname update. Check Summit permissions and hierarchy.')
    result = {'rolesUpdated': True, 'addedRoleIds': sorted(map(str, added)), 'removedRoleIds': sorted(map(str, removed))}
    if terminating:
        result['rolesRemoved'] = True
        try:
            result.update(await summit_terminations.send_notice(target, action))
        except (ValueError, discord.HTTPException) as exc:
            result.update({'delivered': False, 'error': str(exc) if isinstance(exc, ValueError) else 'Discord did not confirm notice delivery.'})
    elif nickname is not None:
        result['nickname'] = nickname
    return result
