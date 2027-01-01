import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from summit_personnel import execute, GUILD, EMPLOYEE, MEMBER, HIGHRANK, RANKS

class Role:
    def __init__(self, id_, position=1):
        self.id = id_
        self.position = position
        self.name = str(id_)
        self.managed = False
        self.permissions = SimpleNamespace()
    def is_default(self): return self.id == GUILD
    def __ge__(self, other): return self.position >= other.position

class PersonnelTests(unittest.IsolatedAsyncioTestCase):
    def setup_case(self):
        old, new = 1516311647315034142, 1516307929463001089
        cert, other, division = 111, 112, 113
        roles = {id_: Role(id_) for id_ in [GUILD, EMPLOYEE, MEMBER, HIGHRANK, old, new, cert, other, division]}
        actor = SimpleNamespace(id=123, roles=[roles[EMPLOYEE], roles[HIGHRANK]])
        target = SimpleNamespace(id=456, bot=False, roles=[roles[i] for i in [GUILD, EMPLOYEE, MEMBER, old, cert, division, other]], top_role=Role(old), guild_permissions=SimpleNamespace(administrator=False), edit=AsyncMock(), send=AsyncMock(return_value=SimpleNamespace(id=789)))
        guild = SimpleNamespace(owner_id=999, me=SimpleNamespace(top_role=Role(998,100)), get_role=roles.get, fetch_member=AsyncMock(side_effect=[actor,target]))
        bot=SimpleNamespace(get_guild=lambda _:guild)
        settings={'revision':1,'workflows':{'fto':{'editors':['123'],'ranks':[{'id':str(new),'additionalRoleIds':[]}],'baseRoleIds':[],'certifications':[{'id':str(cert)}]},'k9':{'editors':[],'ranks':[{'id':str(division),'additionalRoleIds':[]}],'baseRoleIds':[],'certifications':[]}},'extraTerminationRoleIds':[]}
        api=SimpleNamespace(get=AsyncMock(return_value={'settings':settings,'ownerId':'999'}))
        action={'action':'personnel.assign','guildId':str(GUILD),'targetId':'456','scope':'fto','rankId':str(new),'configRevision':1,'certificationIds':[],'updateCertifications':True,'nickname':'Deputy | J. Doe | D-319'}
        return bot,api,action,target,new,old,cert,division,other
    async def test_assignment_preserves_unrelated_roles(self):
        bot,api,action,target,new,old,cert,division,other=self.setup_case()
        result=await execute(bot,api,action,'123')
        ids={r.id for r in target.edit.call_args.kwargs['roles']}
        self.assertEqual(ids,{MEMBER,EMPLOYEE,new,division,other})
        self.assertEqual(result['nickname'],action['nickname'])
    async def test_termination_removes_employment_roles(self):
        bot,api,action,target,new,old,cert,division,other=self.setup_case()
        action.update(action='termination.strip',reportId='fixture',message={'style':'embed','title':'Notice','body':'Roleplay termination','footer':'','color':'#112233'})
        result=await execute(bot,api,action,'123')
        self.assertEqual({r.id for r in target.edit.call_args.kwargs['roles']},{MEMBER,other})
        self.assertTrue(result['rolesRemoved']);self.assertTrue(result['delivered'])
    async def test_reject_unconfigured_certification_and_stale_settings(self):
        bot,api,action,target,*_=self.setup_case()
        action['certificationIds']=['999']
        with self.assertRaises(PermissionError): await execute(bot,api,action,'123')
        target.edit.assert_not_awaited()
        bot,api,action,target,*_=self.setup_case()
        action['configRevision']=0
        with self.assertRaises(ValueError): await execute(bot,api,action,'123')
        target.edit.assert_not_awaited()
    async def test_role_editor_current_membership(self):
        bot,api,action,target,*_=self.setup_case()
        config=api.get.return_value['settings']['workflows']['fto']
        config['editors']=[]
        config['editorRoleIds']=[str(HIGHRANK)]
        result=await execute(bot,api,action,'123')
        self.assertTrue(result['rolesUpdated'])
        target.edit.assert_awaited_once()

    async def test_role_editor_denied_when_role_absent(self):
        bot,api,action,target,*_=self.setup_case()
        config=api.get.return_value['settings']['workflows']['fto']
        config['editors']=[]
        config['editorRoleIds']=['987654321']
        with self.assertRaises(PermissionError):
            await execute(bot,api,action,'123')
        target.edit.assert_not_awaited()

    async def test_authorization_roles_are_not_termination_roles(self):
        bot,api,action,target,new,old,cert,division,other=self.setup_case()
        api.get.return_value['settings']['workflows']['fto']['editorRoleIds']=[str(other)]
        action.update(action='termination.strip',reportId='fixture',message={'style':'embed','title':'Notice','body':'Roleplay termination','footer':'','color':'#112233'})
        result=await execute(bot,api,action,'123')
        self.assertTrue(result['rolesRemoved'])
        self.assertIn(other,{r.id for r in target.edit.call_args.kwargs['roles']})
