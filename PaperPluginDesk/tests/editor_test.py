import codecs,json,sys,tempfile
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import config_edit as e, config_view as v, server_profiles as sp
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    path=root/'config.yml'
    old=codecs.BOM_UTF8+b'option:\r\n  weird-key: "a # b" # keep\r\n'
    path.write_bytes(old);txt=e.decode(old)
    assert v.fields(path)[1][2]=='keep'
    start,end=e.span_for(path,txt,1);assert txt[start:end]=='"a # b"'
    e.save(path,old,txt[:start]+'"new"'+txt[end:])
    assert path.read_bytes()==old.replace(b'"a # b"',b'"new"')
    try:e.save(path,old,'overwrite');raise AssertionError()
    except ValueError:pass
    path=root/'settings.json';original=b'{"a.b":1, "a":{"b":[1, 2]}}';path.write_bytes(original)
    txt=e.decode(original);i,j=e.span_for(path,txt,1);assert txt[i:j]=='[1, 2]'
    e.save(path,original,txt[:i]+'[3]'+txt[j:])
    assert json.loads(path.read_bytes())=={'a.b':1,'a':{'b':[3]}}
    saved=path.read_bytes()
    try:e.save(path,saved,'{}ERROR');raise AssertionError()
    except ValueError:assert saved==path.read_bytes()
    class Var:
        def __init__(self,value):self.value=value
        def get(self):return self.value
        def set(self,value):self.value=value
    desk=Mock();a=str(root/'A');b=str(root/'B')
    desk.root=Var(a);desk.game=Var('26.2');desk.query=Var('world');desk.prefs={'auto_game':'26.2'}
    desk.detect_job=None;desk.bulk_buttons=[];desk.table.get_children.return_value=()
    profiles=object.__new__(sp.Profiles);profiles.desk=desk;profiles.tabs=Mock();profiles.pages={}
    aa,bb=sp.identity(a),sp.identity(b)
    profiles.servers={aa:{'root':a,'name':'Main'},bb:{'root':b,'name':'Test','game':'26.1','query':'map'}}
    with patch('server_profiles.ttk.Frame',side_effect=lambda *_:Mock()): profiles.switch(bb)
    assert desk.game.get()=='26.1' and profiles.servers[aa]['query']=='world'
    profiles.switch(aa);assert desk.game.get()=='26.2' and desk.query.get()=='world'
print('PASS field editing, comment/BOM preservation, percent fallback, JSON, conflict detection and server switching')
