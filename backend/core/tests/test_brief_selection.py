from datetime import datetime,timezone
import unittest
from unittest.mock import patch
from assisthub_core.tools import registry
from assisthub_core.tools.authority import HostAuthority,HostIdentity
from assisthub_core.contracts import make_tool_response

class BriefSelectionTests(unittest.TestCase):
 def test_grant_between_selection_and_dispatch_cannot_add_untracked_reader(self):
  authority=HostAuthority();identity=HostIdentity('p','default','a','shared',1)
  allowed={'get_brief','get_tasks'};reads=[]
  ref=authority.register(current=lambda:identity,permits=lambda i,d,o:o in allowed)
  ctx=registry.ToolContext(lambda:self.fail('unselected SQL'),{},owner_ref='p',authority=authority,binding_ref=ref)
  original=authority.tool_names
  def select(reference,inventory):
   selected=original(reference,inventory)
   allowed.add('get_ai_cost') # review's grant-between-selection barrier
   return selected
  def tasks(*_):
   allowed.discard('get_ai_cost') # revoke after the potential newly added read
   return make_tool_response('get_tasks','ok',datetime.now(timezone.utc).isoformat(),data={'today':[{'task_id':'t','title':'useful'}]})
  def forbidden(*_):reads.append('cost');self.fail('new section was read outside frozen selection')
  with patch.object(authority,'tool_names',side_effect=select),patch.dict(registry._DISPATCH,get_tasks=tasks,get_ai_cost=forbidden):
   result=registry.call_tool('get_brief',{},ctx)
  self.assertEqual(reads,[]);self.assertNotEqual(result['status'],'unavailable')
  self.assertIn('useful',str(result['data']));self.assertEqual(result['data']['ai_cost']['status'],'unavailable')

 def test_selected_section_revoke_after_read_withholds_outward_summary(self):
  authority=HostAuthority();identity=HostIdentity('p','default','a','shared',1)
  allowed={'get_brief','get_tasks'}
  ref=authority.register(current=lambda:identity,permits=lambda i,d,o:o in allowed)
  ctx=registry.ToolContext(lambda:self.fail('unexpected SQL'),{},owner_ref='p',authority=authority,binding_ref=ref)
  def tasks(*_):
   allowed.remove('get_tasks')
   return make_tool_response('get_tasks','ok',datetime.now(timezone.utc).isoformat(),data={'today':[{'title':'withheld'}]})
  with patch.dict(registry._DISPATCH,get_tasks=tasks):result=registry.call_tool('get_brief',{},ctx)
  self.assertEqual(result['status'],'unavailable');self.assertIsNone(result['data'])
if __name__=='__main__':unittest.main()
