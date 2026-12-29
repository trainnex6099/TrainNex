"""Exercise actual bot dispatch with Discord I/O mocked, never a real token."""
import os
os.environ.setdefault('DISCORD_TOKEN','test-only-not-a-real-token')
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
import time
from unittest.mock import AsyncMock, MagicMock, patch
import discord
import main
from test_toneboard import ToneboardTests
import summit_store as store

GUILD = 1516305981078900756
USER = 123456789012345678


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_shift_admin_panel_and_completed_corrections(self):
        from summit_wire import shift_payload

        type_id = store.get_shift_type_by_name(GUILD, "Patrol")["id"]
        target = SimpleNamespace(id=USER + 1, guild=self.guild, display_name="Deputy",
                                 top_role=SimpleNamespace(name="Deputy"))
        panel = main.ShiftAdminView(USER, target)
        self.assertEqual([o.label for o in panel.actions.options],
                         ["View Shift List", "Modify Shift", "Delete Shift", "Clear User Shifts"])
        command = main.shift.get_command("admin")
        self.assertEqual([parameter.name for parameter in command.parameters], ["member"])
        started = store.start_shift(GUILD, target.id, "Deputy", "Deputy", type_id, "12")
        record_id = started["shift_id"]
        with self.assertRaises(ValueError):
            store.manage_completed_shifts(GUILD, target.id, USER, "delete", shift_id=record_id)
        ended = store.end_shift(record_id)
        modified, = store.manage_completed_shifts(GUILD, target.id, USER, "set", shift_id=record_id, seconds=1800)
        self.assertEqual(modified["ended_at"], ended["ended_at"])
        self.assertEqual(shift_payload(modified)["workedSeconds"], 1800)
        self.assertEqual(store.get_shift_user_stats(GUILD, target.id)["total_seconds"], 1800)
        self.assertEqual(store.shift_leaderboard(GUILD)[0]["seconds"], 1800)
        with self.assertRaises(ValueError):
            store.manage_completed_shifts(GUILD, USER, USER, "delete", shift_id=record_id)
        store.manage_completed_shifts(GUILD, target.id, USER, "reset", shift_id=record_id)
        self.assertIsNone(store.get_shift(record_id)["worked_override_seconds"])
        store.manage_completed_shifts(GUILD, target.id, USER, "clear")
        self.assertEqual(store.get_shift(record_id)["status"], "deleted")
        self.assertEqual(store.list_member_shifts(GUILD, target.id), [])
        self.assertEqual(store.shift_leaderboard(GUILD), [])

    async def test_central_loa_admin_panel_permissions_and_state(self):
        store.save_loa_settings(GUILD, {"enabled": True})
        target = SimpleNamespace(id=USER+1, guild=self.guild, display_name="Deputy", mention="<@123>", bot=False,
            display_avatar=SimpleNamespace(url="https://example.invalid/avatar.png"))
        panel = main.LOAAdminView(USER,target)
        command = main.loa.get_command("admin")
        self.assertIsInstance(command, main.app_commands.Command)
        self.assertEqual([p.name for p in command.parameters], ["member"])
        with patch.object(main, "_loa_manage_embed", return_value=discord.Embed()):
            panel.render()
            self.assertFalse(panel.start.disabled)
            self.assertTrue(panel.end.disabled)
            record=store.start_admin_loa(GUILD,target.id,"Deputy","2D",2*86400,"Vacation",USER)
            panel.render()
            self.assertTrue(panel.start.disabled)
            self.assertFalse(panel.extend.disabled)
            self.assertFalse(panel.edit.disabled)
            self.assertFalse(panel.end.disabled)
            modal=main.LOAAdminModal(panel,"edit")
            self.assertEqual(modal.expected_loa_id,record["loa_id"])
            self.assertFalse(modal.duration.required)
            self.assertEqual(modal.reason.default,"Vacation")
            interaction=SimpleNamespace(guild_id=GUILD,guild=self.guild,user=self.member,response=AsyncMock(),followup=AsyncMock(),edit_original_response=AsyncMock())
            with patch.object(main,"_can_review_loa",return_value=True):
                self.assertTrue(await panel.interaction_check(interaction))
                interaction.user=SimpleNamespace(id=USER+2)
                self.assertFalse(await panel.interaction_check(interaction))
                interaction.user=self.member
                interaction.guild_id=GUILD+1
                self.assertFalse(await panel.interaction_check(interaction))
                interaction.guild_id=GUILD
                await main._manage_member_loa(interaction,target,"end",expected_loa_id="STALE")
                self.assertEqual(store.get_current_loa(GUILD,target.id)["status"],"approved")
            with patch.object(main,"_can_review_loa",return_value=False):
                self.assertFalse(await panel.interaction_check(interaction))
            store.end_loa(record["loa_id"],USER)
            panel.render()
            self.assertFalse(panel.start.disabled)
            self.assertTrue(panel.end.disabled)

    async def test_admin_loa_permissions_and_lifecycle(self):
        store.save_loa_settings(GUILD, {"enabled": True})
        member = SimpleNamespace(id=USER + 1, display_name="Deputy", mention="<@123>", bot=False)
        interaction = SimpleNamespace(
            guild=self.guild, user=self.member,
            response=AsyncMock(), followup=AsyncMock(),
        )
        with patch.object(main, "_can_review_loa", return_value=False):
            await main._manage_member_loa(interaction, member, "start", "2D", "Vacation")
        self.assertIsNone(store.get_current_loa(GUILD, member.id))
        with patch.object(main, "_can_review_loa", return_value=True), patch.object(
            main, "sync_loa_record_to_portal", new_callable=AsyncMock
        ) as sync, patch.object(main, "_apply_loa_role", new_callable=AsyncMock) as role:
            await main._manage_member_loa(interaction, member, "start", "2D", "Vacation")
            started = store.get_current_loa(GUILD, member.id)
            self.assertEqual(started["status"], "approved")
            self.assertEqual(started["reviewed_by"], str(self.member.id))
            await main._manage_member_loa(interaction, member, "start", "2D", "Duplicate")
            self.assertEqual(store.get_current_loa(GUILD, member.id)["loa_id"], started["loa_id"])
            await main._manage_member_loa(interaction, member, "extend", "1D")
            self.assertEqual(store.get_current_loa(GUILD, member.id)["end_at"], started["end_at"] + 86400)
            await main._manage_member_loa(interaction, member, "edit", "4D", "Updated reason")
            edited = store.get_current_loa(GUILD, member.id)
            self.assertEqual(edited["reason"], "Updated reason")
            self.assertEqual(edited["end_at"], started["start_at"] + 4 * 86400)
            await main._manage_member_loa(interaction, member, "end")
            self.assertEqual(store.get_loa(started["loa_id"])["status"], "ended")
            self.assertEqual(sync.await_count, 4)
            role.assert_awaited_with(self.guild, member.id, False)

    async def test_restricted_shift_uses_live_roles_and_preserves_permissions(self):
        type_id=store.save_shift_type(GUILD,{'name':'SRT','permitted_role_ids':['999999999999999999']})
        action={'action':'shift.start','guildId':str(GUILD),'vcServer':'12','type':'SRT'}
        with self.assertRaises(PermissionError):
            await main.execute_portal_action(action,str(USER))
        self.assertIsNone(store.get_active_shift(GUILD,USER))
        choices=await main.shift_type_autocomplete(SimpleNamespace(guild=self.guild,user=self.member),'SRT')
        self.assertEqual(choices,[])
        self.member.roles.append(SimpleNamespace(id=999999999999999999))
        self.assertTrue(main.can_use_shift_type(self.member,store.get_shift_type(type_id)))
        await main.execute_portal_action(action,str(USER))
        self.assertEqual(store.get_active_shift(GUILD,USER)['shift_type_name'],'SRT')
        store.save_shift_type(GUILD,{'id':type_id,'name':'SRT edited'})
        self.assertTrue(main.can_use_shift_type(self.member,store.get_shift_type(type_id)))

    async def test_shift_type_autocomplete_and_panel(self):
        store.save_shift_type(GUILD, {'name':'Traffic Enforcement','permitted_role_ids':['1516647746025558017']})
        interaction=SimpleNamespace(guild=self.guild,user=self.member)
        choices=await main.shift_type_autocomplete(interaction,'traffic')
        self.assertEqual([choice.value for choice in choices],['Traffic Enforcement'])
        self.assertEqual(await main.shift_type_autocomplete(SimpleNamespace(guild=None),''),[])
        view=main.ShiftManageView(USER,'Patrol',GUILD)
        self.assertEqual([o.label for o in view.type_picker.options],['Patrol','Traffic Enforcement'])
        view.sync_state(None)
        self.assertFalse(view.type_picker.disabled)
        view.sync_state({'status':'active'})
        self.assertTrue(view.type_picker.disabled)
        self.assertTrue(view.start_btn.disabled)
        self.assertFalse(view.end_btn.disabled)

    async def test_shift_type_cannot_switch_during_active_shift(self):
        record=store.start_shift(GUILD,USER,'Deputy','Deputy',store.get_shift_type_by_name(GUILD,'Patrol')['id'], "12")
        view=main.ShiftManageView(USER,'Patrol',GUILD)
        response=SimpleNamespace(send_message=AsyncMock(),edit_message=AsyncMock())
        await view.select_type(SimpleNamespace(guild=self.guild,user=self.member,response=response))
        response.send_message.assert_awaited_once()
        response.edit_message.assert_not_awaited()
        self.assertEqual(store.get_active_shift(GUILD,USER)['shift_id'],record['shift_id'])

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.original=store.DB_PATH
        store.DB_PATH=Path(self.tmp.name)/'test.db';store.init_shift_db();store.init_loa_db()
        store.save_shift_type(GUILD,{'name':'Patrol','is_default':True})
        self.guild=SimpleNamespace(id=GUILD,fetch_member=AsyncMock(),get_member=MagicMock(return_value=None))
        self.member=MagicMock(spec=discord.Member)
        self.member.name='deputy'
        self.member.id=USER;self.member.guild=self.guild;self.member.display_name='Deputy'
        self.member.top_role=SimpleNamespace(name='Deputy')
        self.member.roles=[SimpleNamespace(id=1516647746025558017)]
        self.member.guild_permissions=SimpleNamespace(administrator=False,manage_guild=False)
        self.guild.fetch_member.return_value=self.member
        self.patches=[patch.object(main.bot,'get_guild',return_value=self.guild)]
        for name in ['publish_portal_state','sync_shift_record_to_portal','sync_loa_record_to_portal','_apply_shift_roles','_shift_log','_apply_loa_role','_loa_log','_send_loa_dm','_edit_loa_request_message']:
            self.patches.append(patch.object(main,name,AsyncMock()))
        for p in self.patches:p.start()
        main.HYDRATED_GUILDS.add(GUILD)
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        main.HYDRATED_GUILDS.discard(GUILD);store.DB_PATH=self.original;self.tmp.cleanup()
    async def test_manual_directory_refresh_fetches_live_discord_roles_and_channels(self):
        self.guild.roles=[];self.guild.channels=[]
        self.guild.fetch_roles=AsyncMock(return_value=[SimpleNamespace(id=11,name='Renamed role',position=2,color=SimpleNamespace(value=123),managed=False,is_default=lambda:False)])
        self.guild.fetch_channels=AsyncMock(return_value=[SimpleNamespace(id=22,name='new-channel',position=1,type=SimpleNamespace(value=0),category_id=None)])
        api=SimpleNamespace(configured=True,_directory_fingerprints={(str(GUILD),'roles'):'old'},sync_roles=AsyncMock(),sync_channels=AsyncMock())
        with patch.object(main,'SUMMIT_API',api):
            await main.sync_guild_directory_to_portal(self.guild,fresh=True)
        self.guild.fetch_roles.assert_awaited_once();self.guild.fetch_channels.assert_awaited_once()
        self.assertEqual(api.sync_roles.await_args.args[1][0]['name'],'Renamed role')
        self.assertEqual(api.sync_channels.await_args.args[1][0]['name'],'new-channel')
        self.assertNotIn((str(GUILD),'roles'),api._directory_fingerprints)

    async def test_manual_directory_refresh_reports_failed_upload(self):
        self.guild.fetch_roles=AsyncMock(return_value=[]);self.guild.fetch_channels=AsyncMock(return_value=[])
        api=SimpleNamespace(configured=True,_directory_fingerprints={},sync_roles=AsyncMock(side_effect=RuntimeError('offline')),sync_channels=AsyncMock())
        with patch.object(main,'SUMMIT_API',api):
            with self.assertRaisesRegex(ValueError,'Could not refresh roles'):
                await main.sync_guild_directory_to_portal(self.guild,fresh=True)

    async def test_portal_start_discord_end_same_shift(self):
        result=await main.execute_portal_action({'action':'shift.start','guildId':str(GUILD),'vcServer':'12','type':'Patrol'},str(USER))
        interaction=SimpleNamespace(guild=self.guild,user=self.member,response=SimpleNamespace(defer=AsyncMock()),edit_original_response=AsyncMock(),followup=SimpleNamespace(send=AsyncMock()))
        with patch.object(main,'_shift_manage_embed',return_value=discord.Embed()):
            view=main.ShiftManageView(USER,'Patrol')
            await view.end_btn.callback(interaction)
        self.assertEqual(store.get_shift(result['shiftId'])['status'],'ended')
        self.guild.fetch_member.assert_awaited_once_with(USER)
    async def test_stale_portal_employee_role_rejected(self):
        self.member.roles=[]
        with self.assertRaises(PermissionError):
            await main.execute_portal_action({'action':'shift.start','guildId':str(GUILD),'vcServer':'12'},str(USER))
        self.assertEqual(store.list_active_shifts(GUILD),[])

    async def test_reset_requires_owner_even_for_employee(self):
        with patch.object(main.HELPDESK,'config',AsyncMock(return_value={'ownerId':'987'})):
            with self.assertRaises(PermissionError):
                await main.execute_portal_action({'action':'system.reset','guildId':str(GUILD),'target':'shifts','confirmation':'RESET SHIFTS'},str(USER))

    async def test_reset_retains_shift_history_and_saves_backup(self):
        shift_type=store.get_shift_type_by_name(GUILD,'Patrol')
        record=store.start_shift(GUILD,USER,'Deputy','Deputy',shift_type['id'], "12")
        with patch.object(main.HELPDESK,'config',AsyncMock(return_value={'ownerId':str(USER)})),patch.object(store,'DATA_DIR',Path(self.tmp.name)),patch.object(main.HELPDESK.store,'path',Path(self.tmp.name)/'helpdesk.db'):
            result=await main.execute_portal_action({'action':'system.reset','guildId':str(GUILD),'target':'shifts','confirmation':'RESET SHIFTS'},str(USER))
        self.assertEqual(store.get_shift(record['shift_id'])['status'],'ended')
        self.assertTrue(result['historyRetained'])
        self.assertTrue(list((Path(self.tmp.name)/'backups').glob('*/test.db')))

    async def test_reset_requires_exact_confirmation(self):
        with patch.object(main.HELPDESK,'config',AsyncMock(return_value={'ownerId':str(USER)})):
            with self.assertRaises(ValueError):
                await main.execute_portal_action({'action':'system.reset','guildId':str(GUILD),'target':'shifts','confirmation':'yes'},str(USER))
    async def test_foreign_loa_cannot_be_reviewed(self):
        r=store.create_loa_request('999','123','Other','1D',86400,'Leave')
        with self.assertRaises(ValueError):
            await main.execute_portal_action({'action':'loa.approve','guildId':str(GUILD),'recordId':r['loa_id']},str(USER))
        self.assertEqual(store.get_loa(r['loa_id'])['status'],'pending')
    async def test_nonreviewer_cannot_approve_loa(self):
        r=store.create_loa_request(GUILD,'123','Other','1D',86400,'Leave')
        with self.assertRaises(PermissionError):
            await main.execute_portal_action({'action':'loa.approve','guildId':str(GUILD),'recordId':r['loa_id']},str(USER))
    async def test_disabled_shift_system_rejected(self):
        store.save_shift_settings(GUILD,{'enabled':False})
        with self.assertRaises(ValueError):
            await main.execute_portal_action({'action':'shift.start','guildId':str(GUILD),'vcServer':'12','type':'Patrol'},str(USER))
    async def test_stale_shift_id_cannot_end_new_shift(self):
        await main.execute_portal_action({'action':'shift.start','guildId':str(GUILD),'vcServer':'12','type':'Patrol'},str(USER))
        with self.assertRaises(ValueError):
            await main.execute_portal_action({'action':'shift.end','guildId':str(GUILD),'recordId':'S-OLD'},str(USER))
        self.assertIsNotNone(store.get_active_shift(GUILD,USER))

    async def test_portal_training_claim_cannot_be_claimed_again_in_discord(self):
        self.member.roles.append(SimpleNamespace(id=12345))
        data={'queue':[USER],'offers':{'offer-1':{'state':'pending','trainer_id':USER,'trainee_id':987,
              'approval_url':'https://discord.com/channels/1/2/3','expires_at':time.time()+60}},
              'pending':{},'processed_approval_messages':[]}
        with patch.object(main,'TRAINING_SERVER_ID',GUILD),patch.object(main,'FTO_ROLE_ID',12345),patch.object(main,'DATA',data),patch.object(main,'save_data'),patch.object(main,'resolve_user',AsyncMock(return_value=None)),patch.object(main,'send_claim_notification',AsyncMock()) as notify:
            await main.execute_portal_action({'action':'training.claim','guildId':str(GUILD),'offerId':'offer-1'},str(USER))
            interaction=SimpleNamespace(user=self.member,response=SimpleNamespace(send_message=AsyncMock()))
            await main.handle_offer_claim(interaction,'offer-1')
            self.assertEqual(data['offers']['offer-1']['state'],'claimed')
            self.assertEqual(data['pending']['987']['claimed_by'],USER)
            notify.assert_awaited_once()

    async def test_training_queue_requires_manager_role(self):
        with patch.object(main,'TRAINING_SERVER_ID',GUILD):
            with self.assertRaises(PermissionError):
                await main.execute_portal_action({'action':'training.add','guildId':str(GUILD),'trainerId':str(USER)},str(USER))


if __name__=='__main__':unittest.main()
