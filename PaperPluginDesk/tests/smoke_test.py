import io,json,sys,socket,threading,zipfile,tempfile,hashlib,base64,re
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import config_view as c,operations as o,paperdesk as p,notifications as n
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);plugins=root/'plugins';plugins.mkdir(); logs=root/'logs';logs.mkdir()
 props=root/'server.properties';props.write_text('max-players=20\nrcon.password=x\n')
 assert c.fields(props)[0]==('max-players','20','-','')
 assert c.fields(props)[1][1]=='••••'
 conf=plugins/'Example';conf.mkdir();f=conf/'config.yml';f.write_text('settings:\n  # Time in seconds\n  cooldown: 10\n',encoding='utf8')
 assert c.fields(f)[1][2]=='Time in seconds' and c.config_paths(root,'Example',[])==[f]
 assert c.config_paths(root,'Example',[str(props)])==[props]
 assert props in c.config_paths(root,None,[])
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen()
 port=listener.getsockname()[1];props.write_text('server-port='+str(port))
 def serve():
  with listener,listener.accept()[0] as conn:
   conn.recv(4096);data=b'{"version":{"name":"Paper"}}'; body=b'\0'+o.varint(len(data))+data;conn.sendall(o.varint(len(body))+body)
 threading.Thread(target=serve).start();assert o.status(root)=='실행 중'
 def jar(v):
  buf=io.BytesIO()
  with zipfile.ZipFile(buf,'w') as z:z.writestr('plugin.yml','name: Example\nversion: '+v)
  return buf.getvalue()
 old=plugins/'Example-1.jar';old.write_bytes(jar('1'))
 staged=jar('2');file=dict(filename='Example-2.jar',hashes={'sha512':hashlib.sha512(staged).hexdigest()},primary=True)
 v=dict(version_number='2',files=[file]);oldrow=dict(path=old,hash=p.digest(old),version={'version_number':'1'})
 (logs/'latest.log').write_text('[Example] Error occurred while enabling Example\n')
 with patch.object(p,'download',side_effect=lambda f,path:path.write_bytes(staged)):
  stages=[];p.commit(plugins,v,oldrow,stages.append);assert len(stages)==3
 record=next((root/'paperdesk-backups').glob('*.history.json'));r=json.loads(record.read_text())
 assert '오류' not in o.loading(root,r)[0]
 with (logs/'latest.log').open('a') as out:out.write('[Example] Enabling Example v2\nDone (2s)!\n')
 assert '시작 완료' in o.loading(root,r)[0]
 o.restore(root,record,r);assert p.digest(old)==oldrow['hash'] and not (plugins/'Example-2.jar').exists()
 assert json.loads(record.read_text())['state']=='복원됨'
 script=n.task_script('paperdesk-'+'a'*32,True,('127.0.0.1',port))
 payload=base64.b64decode(re.findall(r'EncodedCommand ([A-Za-z0-9+/=]+)',script)[-1]).decode('utf-16le')
 assert 'BeginConnect' in payload and str(port) in payload and len(n.encode(script))+1000<32767
 with patch.object(p,'api') as api:
  p.search('26.2','map',0,'downloads');assert api.call_args.args[1]['index']=='downloads'
print('PASS settings/manual override/Korean units/secret masking/Minecraft status/update stages/history/rollback/log freshness/search sort/notification payload')
