import sys,tempfile
from pathlib import Path
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import paperdesk as p
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);(root/'plugins').mkdir()
 d=Mock();d.busy=False;d.auto_due={};d.mode='search'
 d.profiles.servers={'k':dict(name='server',root=tmp,game='26.2',auto_update=True)}
 d.run.side_effect=lambda label,job,done:done(job())
 for state,applies in [('실행 중',False),('확인 불가',False),('포트 닫힘',True)]:
  d.auto_due.clear()
  with patch.object(p,'comparisons',return_value=[{'status':p.UPDATE}]),patch.object(p.operations,'status',return_value=state),patch.object(p,'apply_batch',return_value=(['example'],[])) as batch:
   p.Desk.auto_tick(d);assert batch.called==applies
   p.Desk.auto_tick(d);assert batch.call_count==int(applies)
print('PASS periodic apply, running/unknown deferral and cooldown')
