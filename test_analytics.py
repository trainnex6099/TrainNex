import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from summit_analytics import match_message, duration_seconds

def message(title, fields=(), footer='', bot=True):
    return NS(id=1516991032439345204, author=NS(id=1516991032439345205,bot=bot), webhook_id=None, content='',
              created_at=datetime(2026,12,30,3,tzinfo=timezone.utc),
              embeds=[NS(title=title,fields=[NS(name=n,value=v) for n,v in fields],footer=NS(text=footer))])

class AnalyticsTest(unittest.TestCase):
    def test_minimum_duration_and_type(self):
        src={'kind':'patrol-shifts','eventText':'shift ended;shift completed','requiredText':'patrol'}
        for time, expected in [('4 minutes, 59 seconds',False),('5 minutes',True),('1 hour, 7 seconds',True),('00:05:00',True),('not a duration',False)]:
            m=message('Shift Ended • Patrol',[('Total Time on Shift',time)],'Shift ID: P-100')
            event=match_message(m,src)
            self.assertEqual(bool(event),expected)
            if event:
                self.assertEqual(event['recordId'],'P-100')
        self.assertIsNone(match_message(message('Shift Started • Patrol',[('Total Time on Shift','1 hour')]),src))
        self.assertIsNone(match_message(message('Shift Ended • Mass Patrol',[('Total Time on Shift','1 hour')]),src))
        self.assertIsNone(match_message(message('Shift Break Ended • Patrol',[('Total Time on Shift','1 hour')]),src))
        self.assertEqual(duration_seconds('2h 15m'),8100)
    def test_shift_guy_legacy_footer_and_duration(self):
        src={'kind':'patrol-shifts','eventText':'shift ended;shift completed','requiredText':'patrol'}
        m=message('Shift Ended • Patrol',[('Total Time','2 hours, 12 minutes, 15 seconds')], 'Ended by @example • Shift ID: 1587279451679683918')
        event=match_message(m,src)
        self.assertEqual(event['recordId'],'1587279451679683918')
        m.embeds[0].fields=[]
        m.embeds[0].description='**Staff Member:** @Example\n**Total Time:** 2 hours, 12 minutes, 15 seconds'
        self.assertEqual(match_message(m,src)['recordId'],'1587279451679683918')
        m.embeds[0].description='**Total Time:** 4 minutes, 59 seconds'
        self.assertIsNone(match_message(m,src))

    def test_apps_and_loa(self):
        src={'kind':'department-applications','requiredText':'department application','acceptedText':'response approved','deniedText':'response denied'}
        self.assertEqual(match_message(message('WCSO Department Application | Response Approved',[('Response ID','123')]),src)['metric'],'accepted')
        self.assertEqual(match_message(message('WCSO Department Application | Response Denied'),src)['metric'],'denied')
        self.assertIsNone(match_message(message('WCSO Department Application | Response Approved',bot=False),src))
        self.assertIsNone(match_message(message('TEU Application | Response Approved'),src))
        div={'kind':'division-applications','requiredText':'application','acceptedText':'response approved','division':'Mixed divisions'}
        self.assertEqual(match_message(message('WCSO TEU Application | Response Approved'),div)['division'],'TEU')
        self.assertIsNone(match_message(message('WCSO Department Application | Response Approved'),div))
        loa={'kind':'loa','acceptedText':'leave of absence approved','deniedText':'leave of absence denied'}
        self.assertEqual(match_message(message('Leave of Absence Approved',footer='ID: LOA-123'),loa)['recordId'],'LOA-123')
        self.assertIsNone(match_message(message('Leave of Absence Ended'),loa))
    def test_mass(self):
        src={'kind':'mass-patrols','eventText':'mass patrol hosted;mass patrol completed'}
        self.assertEqual(match_message(message('Mass Patrol Hosted',bot=False),src)['metric'],'mass-patrol')
        self.assertIsNone(match_message(message('Mass Patrol Hosted - Cancelled'),src))
        self.assertIsNone(match_message(message('Upcoming Mass Patrol'),src))
        src['eventText'] += ';mass shift announcement'
        m=message('',bot=False)
        m.content="For nostalgia purposes... @WCSO Employees\n# Whatcom County Sheriff’s Office | Mass Shift Announcement\n**DATE:** December 28, 2026\n**TIME:** 5:00 PM\n**HOST:** <@1516305981078900756>"
        event=match_message(m,src)
        self.assertEqual(event['eventDate'],'2026-12-28')
        self.assertTrue(event['recordId'].startswith('MASS-'))
        m.content=m.content.replace('December 28, 2026','December 28, 2099')
        self.assertIsNone(match_message(m,src))
