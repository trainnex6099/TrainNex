"""Read-only, owner-authorized Discord analytics backfill. No message bodies leave Discord."""
from datetime import date, datetime, time, timedelta, timezone
import re
import hashlib
from zoneinfo import ZoneInfo

PATH = '/api/summit/analytics'
TZ = ZoneInfo('America/Los_Angeles')
MAX_MESSAGES = 5000
UNITS = {'w': 604800, 'd': 86400, 'h': 3600, 'm': 60, 's': 1}
DURATION_PART = re.compile(r'(\d+(?:\.\d+)?)\s*(weeks?|w|days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b', re.I)
RECORD_ID = re.compile(r'^[A-Za-z0-9_-]{1,100}$')


def clean(value):
    return re.sub(r'^[^\w]+|[^\w]+$', '', str(value or '').strip()).casefold()


def includes(value, terms):
    return any(p.strip().casefold() in value.casefold() for p in (terms or '').split(';') if p.strip())


def duration_seconds(value):
    value = str(value or '').strip().strip('*` ')
    match = re.fullmatch(r'(\d+):(\d{2})(?::(\d{2}))?', value)
    if match:
        a, b, c = match.groups()
        if int(b) >= 60 or c is not None and int(c) >= 60:
            return None
        return int(a) * (3600 if c is not None else 60) + int(b) * (60 if c is not None else 1) + int(c or 0)
    parts = list(DURATION_PART.finditer(value))
    if not parts or re.sub(r'[,\s]+', '', DURATION_PART.sub('', value)):
        return None
    return sum(float(p[1]) * UNITS[p[2].lower()[0]] for p in parts)


def candidates(message):
    # A report's title is authoritative; never match on a reason, free-form
    # discussion, quoted application, or other private description.
    for embed in getattr(message, 'embeds', []):
        title = str(getattr(embed, 'title', '') or '')
        fields = {clean(f.name): str(f.value) for f in getattr(embed, 'fields', [])}
        # Shift Guy may put the labeled duration in the embed description instead of fields.
        for line in str(getattr(embed, 'description', '') or '').splitlines():
            field = re.match(r'^\s*\*{0,2}([^:]{1,50}):\*{0,2}\s*(.+)$', line)
            if field:
                fields.setdefault(clean(field[1]), field[2])
        footer = str(getattr(getattr(embed, 'footer', None), 'text', '') or '')
        if title:
            yield title, fields, footer
    content = str(getattr(message, 'content', '') or '')
    if content:
        lines = [l.strip() for l in content.splitlines() if l.strip()]
        if lines:
            fields = {}
            for line in lines:
                field = re.match(r'^\s*\*{0,2}([^:]{1,50}):\*{0,2}\s*(.+)$', line)
                if field:
                    fields[clean(field[1])] = field[2]
            yield lines[0], fields, ''
            for line in lines[1:]:
                if re.match(r'^#{1,6}\s+', line) or re.search(r"whatcom county sheriff.?s office\s*\|\s*mass (?:shift|patrol)", line, re.I):
                    yield line, fields, ''


def scheduled_mass(fields):
    raw = fields.get('date', '').strip('*` ')
    raw_time = fields.get('time', '').strip('*` ')
    host = fields.get('host', '').strip()
    if not raw or not raw_time or not host:
        return None
    parsed = None
    for pattern in ('%B %d, %Y', '%b %d, %Y', '%m/%d/%Y', '%Y-%m-%d'):
        try:
            parsed = datetime.strptime(raw, pattern).date()
            break
        except ValueError:
            pass
    if parsed is None:
        return None
    local_now = datetime.now(TZ)
    if parsed > local_now.date():
        return None
    normalized_time = re.sub(r'\s+(?:PST|PDT|PT)$', '', raw_time, flags=re.I)
    clock = None
    for pattern in ('%I:%M %p', '%I %p', '%H:%M'):
        try:
            clock = datetime.strptime(normalized_time, pattern).time()
            break
        except ValueError:
            pass
    if parsed == local_now.date() and (clock is None or datetime.combine(parsed, clock, TZ) > local_now):
        return None
    key = 'MASS-' + hashlib.sha256((parsed.isoformat()+'|'+str(clock or normalized_time.casefold())+'|'+host.casefold()).encode()).hexdigest()[:24]
    return parsed.isoformat(), key


def record_id(fields, footer, kind):
    names = {'department-applications': ('application id', 'response id', 'submission id'),
             'division-applications': ('application id', 'response id', 'submission id'),
             'patrol-shifts': ('shift id',), 'mass-patrols': ('event id', 'patrol id'),
             'loa': ('loa id', 'request id', 'id')}[kind]
    for name in names:
        value = fields.get(name, '').strip('*` ')
        if RECORD_ID.fullmatch(value):
            return value
        m = re.search(r'(?:^|[•|]\s*)' + re.escape(name) + r'\s*:\s*[` ]*([A-Za-z0-9_-]{1,100})[` ]*$', footer, re.I)
        if m:
            return m[1]
    return None


def match_message(message, source):
    kind = source['kind']
    author_id = str(message.author.id)
    if source.get('authorId') and source['authorId'] != author_id:
        return None
    # App, shift and LOA decision logs are automated bot/webhook posts by default.
    # An explicit author ID allows a known human recorder.
    if kind != 'mass-patrols' and not source.get('authorId') and not (getattr(message.author, 'bot', False) or getattr(message, 'webhook_id', None)):
        return None
    for title, fields, footer in candidates(message):
        required = source.get('requiredText', '')
        if required and not includes(title, required):
            # Older logs may put their shift/application type in a named field instead.
            if not any(includes(fields.get(n, ''), required) for n in ('shift type', 'type', 'application type', 'application')):
                continue
        metric = None
        scheduled = None
        if kind in ('department-applications', 'division-applications', 'loa'):
            accepted = includes(title, source.get('acceptedText'))
            denied = includes(title, source.get('deniedText'))
            if accepted and denied:
                continue
            if kind == 'department-applications':
                metric = 'accepted' if accepted else 'denied' if denied else None
            elif kind == 'loa':
                metric = 'loa-approved' if accepted else None
            elif accepted and not includes(title, 'department application'):
                metric = 'division-accepted'
        elif includes(title, source.get('eventText')):
            if kind == 'mass-patrols':
                if includes(title, 'cancelled;canceled') or includes(str(getattr(message,'content','')), 'mass shift cancelled;mass shift canceled;mass patrol cancelled;mass patrol canceled'):
                    continue
                if includes(title, 'announcement'):
                    scheduled = scheduled_mass(fields)
                    if scheduled:
                        metric = 'mass-patrol'
                elif not includes(title, 'scheduled;upcoming'):
                    metric = 'mass-patrol'
            elif kind == 'patrol-shifts':
                # A Patrol shift must be a completed regular patrol, never a break,
                # mass patrol, or another division merely mentioning patrol.
                shift_type = fields.get('shift type') or fields.get('type') or title
                normalized = re.sub(r'[^a-z0-9]', '', shift_type.casefold())
                valid_type = normalized in ('patrol', 'patrolshift', 'regularpatrol', 'regularpatrolshift', 'patroldivision', 'standardpatrol')
                if not fields.get('shift type') and not fields.get('type'):
                    valid_type = bool(re.search(r'\b(?:shift ended|shift completed)\s*[-–—•|:]?\s*(?:regular |standard )?patrol(?: shift)?\s*$', title, re.I))
                if not valid_type or includes(title, 'break;cancelled;canceled'):
                    continue
                durations = [duration_seconds(fields[n]) for n in ('total time on shift', 'worked time', 'time worked', 'worked duration', 'shift duration', 'total duration', 'duration', 'total time') if n in fields]
                duration = next((d for d in durations if d is not None), None)
                if duration is None or duration < 300:
                    continue
                metric = 'patrol-shift'
        if not metric:
            continue
        created = message.created_at.astimezone(timezone.utc)
        result = {'messageId': str(message.id), 'authorId': author_id, 'date': created.astimezone(TZ).date().isoformat(),
                  'time': created.isoformat(), 'metric': metric}
        rid = record_id(fields, footer, kind)
        if scheduled:
            result['eventDate'], rid = scheduled
        if rid:
            result['recordId'] = rid
        if metric == 'division-accepted' and source.get('division') == 'Mixed divisions':
            division = fields.get('division') or re.split(r'\bapplication\b', title, maxsplit=1, flags=re.I)[0]
            division = re.sub(r'^\W*(?:WCSO\s+)?', '', division, flags=re.I).strip(' |•:-')
            # Accept known division labels only; never export free-form application text.
            known = {'fto': 'FTO', 'field training': 'FTO', 'field training officer': 'FTO',
                     'srt': 'SRT', 'special response team': 'SRT', 'teu': 'TEU', 'traffic enforcement unit': 'TEU',
                     'k-9': 'K-9', 'k9': 'K-9', 'canine': 'K-9', 'ia': 'IA', 'internal affairs': 'IA',
                     'dispatch': 'Dispatch', 'dispatcher': 'Dispatch', 'dispatch division': 'Dispatch',
                     'public relations': 'Public Relations', 'pr': 'Public Relations'}
            result['division'] = known.get(division.casefold(), 'Mixed divisions')
        return result
    return None


async def execute(bot, api, action, actor_id):
    data = await api.get(PATH)
    if not data.get('ownerId') or str(actor_id) != str(data['ownerId']):
        raise PermissionError('Only the portal owner can scan Discord history.')
    settings = data.get('settings', {})
    source = next((s for s in settings.get('sources', []) if s['id'] == action.get('sourceId')), None)
    if not source or settings.get('revision') != action.get('configRevision'):
        raise ValueError('Source rules changed. Save and scan again.')
    if source['guildId'] != action.get('guildId') or source['guildId'] not in data.get('guilds', []):
        raise PermissionError('Source server is not configured.')
    first, last = date.fromisoformat(action['from']), date.fromisoformat(action['to'])
    cutoff = settings.get('massCutover') if source['kind'] == 'mass-patrols' else settings.get('patrolCutover') if source['kind'] == 'patrol-shifts' else ''
    if first > last or first < date.fromisoformat(source['firstDate']) or last > datetime.now(TZ).date() or cutoff and last >= date.fromisoformat(cutoff):
        raise ValueError('Invalid date range for this source.')
    channel = bot.get_channel(int(source['channelId']))
    if channel is None:
        try:
            channel = await bot.fetch_channel(int(source['channelId']))
        except Exception as exc:
            raise PermissionError('Summit could not read that Discord channel.') from exc
    if str(getattr(getattr(channel, 'guild', None), 'id', '')) != source['guildId'] or not hasattr(channel, 'history'):
        raise PermissionError('Source is not a message channel in the selected server.')
    permissions = channel.permissions_for(channel.guild.me)
    if not permissions.view_channel or not permissions.read_message_history:
        raise PermissionError('Give Summit View Channel and Read Message History in this log channel.')
    start = datetime.combine(first, time.min, TZ).astimezone(timezone.utc)
    end = datetime.combine(last + timedelta(days=1), time.min, TZ).astimezone(timezone.utc)
    batch, scanned = [], 0
    async for message in channel.history(limit=MAX_MESSAGES + 1, after=start-timedelta(milliseconds=1), before=end, oldest_first=True):
        local = message.created_at.astimezone(TZ).date()
        if not first <= local <= last:
            continue
        scanned += 1
        if scanned > MAX_MESSAGES:
            raise ValueError('Over 5,000 messages. Scan shorter date ranges; no partial counts were published.')
        event = match_message(message, source)
        if event:
            batch.append(event)
        if len(batch) >= 50:
            result = await api.request('POST', PATH+'/import', payload={'runId':action['runId'], 'events':batch})
            if not result.get('ok'):
                raise ValueError('Portal rejected an import batch.')
            batch = []
    if batch:
        result = await api.request('POST', PATH+'/import', payload={'runId':action['runId'], 'events':batch})
        if not result.get('ok'):
            raise ValueError('Portal rejected an import batch.')
    result = await api.request('POST', PATH+'/import', payload={'runId':action['runId'], 'finalize':True, 'scanned':scanned})
    if not result.get('ok'):
        raise ValueError('Portal could not finalize the scan.')
    return {'scanned':scanned, 'matched':result['matched'], 'from':action['from'], 'to':action['to']}
