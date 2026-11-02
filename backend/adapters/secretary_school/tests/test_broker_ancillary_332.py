import array,json,os,socket,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from adapters.secretary_school import broker

class FakeBroker:
 extraction_capability=None
 def __init__(self):self.calls=[]
 async def call(self,name,args,credential):
  self.calls.append(name);return {'status':'ok','data':'called'}
 def cancel(self):pass

class BrokerAncillary(unittest.TestCase):
 def test_ordinary_accepts_no_descriptors_and_rejects_scm(self):
  with tempfile.TemporaryDirectory(prefix='r332-') as d:
   obj=FakeBroker();s=broker.BrokerServer(Path(d)/'b',obj,school_uid=os.geteuid());s.start()
   try:
    packet=(json.dumps(dict(tool='ordinary',arguments={},credential={}))+'\n').encode()
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as c:
     c.connect(str(Path(d)/'b'));c.sendall(packet);self.assertEqual(json.loads(c.makefile('rb').readline())['status'],'ok')
    fd=os.open(Path(d)/'fd',os.O_CREAT|os.O_RDWR,0o600)
    try:
     with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as c:
      c.connect(str(Path(d)/'b'));c.sendmsg([packet],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[fd]))]);reply=c.makefile('rb').readline()
      self.assertNotEqual(json.loads(reply).get('status'),'ok')
     self.assertEqual(obj.calls,['ordinary'])
    finally:os.close(fd)
   finally:s.stop()
 def test_late_descriptor_closed_before_dispatch(self):
  with tempfile.TemporaryDirectory(prefix='r332-') as d:
   obj=FakeBroker();server=broker.BrokerServer(Path(d)/'b',obj,school_uid=os.geteuid());server.start()
   fd=os.open(Path(d)/'fd',os.O_CREAT|os.O_RDWR,0o600); target=os.fstat(fd); closed=[];real_close=os.close
   def observe(x):
    try:
     st=os.fstat(x)
     if x!=fd and (st.st_dev,st.st_ino)==(target.st_dev,target.st_ino):closed.append(x)
    except OSError:pass
    return real_close(x)
   try:
    with patch.object(broker.os,'close',side_effect=observe):
     with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as c:
      c.connect(str(Path(d)/'b'));c.sendall(b'{');c.sendmsg([b'"tool":"ordinary","arguments":{},"credential":{}}\n'],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[fd]))]);reply=c.makefile('rb').readline()
      self.assertNotEqual(json.loads(reply).get('status'),'ok')
    self.assertTrue(closed);self.assertEqual(obj.calls,[])
   finally:real_close(fd);server.stop()
if __name__=='__main__':unittest.main(verbosity=2)
