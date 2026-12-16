"""Black-box test for a new empty local instance. No key or third-party request."""
import json
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import build_opener, ProxyHandler, Request


def verify(url):
    endpoint=urlparse(url)
    if endpoint.scheme!='http' or endpoint.hostname not in ('127.0.0.1','localhost') or endpoint.path:
        raise ValueError('Укажите локальный URL без пути.')
    client=build_opener(ProxyHandler({}))
    headers={}
    def api(path,body=None,expect=200):
        try:
            request=Request(url+path,headers=headers,data=json.dumps(body).encode() if body is not None else None)
            with client.open(request,timeout=12) as res:
                assert res.status==expect, (path,res.status)
                return json.loads(res.read()) if res.headers.get_content_type()=='application/json' else res.read()
        except HTTPError as exc:
            if exc.code!=expect:
                raise
            exc.close()

    assert api('/api/tasks')==[] and api('/api/documents')==[], 'Smoke requires an empty data directory'
    assert b'reviewform' in api('/') and b'openTask' in api('/static/app.js')
    api('/api/examples',{},403)
    boot=api('/api/bootstrap')
    assert not boot['gigachat']['configured'], 'Use an isolated instance without credentials'
    assert boot['version'] and boot['build'] and boot['instance']
    headers.update({'Content-Type':'application/json','X-CSRF-Token':boot['csrf']})
    docs=api('/api/examples',{})['selected']
    ids={('supplier' if k=='suppliers' else k)+'_id':v for k,v in docs.items()}
    job=api('/api/tasks',dict(ids,title='Проверка сборки',mode='demo'))
    path='/api/tasks/'+job['id']
    until=time.monotonic()+40
    while time.monotonic()<until:
        state=api(path)
        if state['status'] not in ('queued','running'):
            break
        time.sleep(.25)
    assert state['status']=='completed',state.get('error')
    findings=state['result']['findings']
    assert {'advance','total','payment','delivery','warranty'}=={f['id'] for f in findings}
    for name in ['sheet','docx','json']:
        api(path+'/export/'+name,expect=403)
    api(path+'/send-test',{'revision':1},400)
    api(path+'/approve',{'revision':1},400)
    for f in findings:
        f['decision']='accepted' if f['id']=='delivery' else 'rejected'
    saved=api(path+'/decisions',dict(revision=1,findings=findings))
    revision=saved['revision']
    assert len(api(path+f'/preview?revision={revision}')['rows'])==1
    api(path+'/approve',dict(revision=revision-1),400)
    api(path+'/approve',dict(revision=revision))
    api(path+f'/export/docx?revision={revision-1}',expect=409)
    assert api(path+'/export/docx').startswith(b'PK')
    assert api(path+'/export/sheet').startswith(b'PK')
    assert len(api(path+'/export/json')['result']['findings'])==5
    print(f"OK {boot['version']} · local review, approval gate, 3 exports")


if __name__=='__main__':
    verify(sys.argv[1])
