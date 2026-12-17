"""成品进程测试。用临时数据库启动两次，检查两站数据、收藏持久化和同源限制。"""
import http.client
import json
from pathlib import Path
import os
import re
import socket
import subprocess
from tempfile import TemporaryDirectory
import time

EXE = Path(os.environ.get("CHARGE_EXE", Path(__file__).resolve().parents[1]/'dist'/'充电时刻.exe')).resolve()
with TemporaryDirectory() as tmp:
    for n in range(2):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port=s.getsockname()[1]
        url=f'http://127.0.0.1:{port}'
        env=dict(os.environ,PATH=os.environ["SystemRoot"]+r"\System32")
        proc=subprocess.Popen([str(EXE),'--data-dir',tmp,'--no-window','--port',str(port)],
                              env=env, cwd=tmp, creationflags=subprocess.CREATE_NO_WINDOW)
        def call(name=None, data=None, key='', origin=url, expected=200):
            client=http.client.HTTPConnection('127.0.0.1',port,timeout=3)
            try:
                if name is None:
                    client.request('GET','/')
                else:
                    client.request('POST','/api/'+name,json.dumps(data or {}),{'X-Local-Key':key,'Origin':origin})
                resp=client.getresponse()
                body=resp.read()
                assert resp.status==expected,(resp.status,body[:120])
                return json.loads(body) if name else body.decode()
            finally:
                client.close()
        try:
            for i in range(65):
                assert proc.poll() is None,proc.returncode
                try:
                    home=call()
                except OSError:
                    time.sleep(.2)
                    continue
                break
            else:
                raise SystemExit('EXE failed to start')
            key=re.search(r'name="local-key" content="([^"]+)"',home)[1]
            assert 'data-action="quit"' in home
            call('quit',expected=403)
            call('ping',key=key,origin="http://elsewhere.invalid",expected=403)
            call('start',expected=403)
            state=call('ping',key=key)
            assert not state['exiting']
            assert state['state']=='idle' and state['refresh'] is False and state['skipped']==0
            assert '只采新站（默认）' in home
            rows=call('stations',key=key)['stations']
            assert len(rows)==2 and sum(len(s['periods']) for s in rows)==15
            assert rows[0]['favorite']==bool(n)
            if not n:
                call('favorite',dict(id=rows[0]['id'],value=True),key)
            call('quit',key=key)
            assert proc.wait(timeout=10)==0
            print("EXE pass",n+1,"stations",len(rows),"favorite",rows[0]['favorite'])
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
