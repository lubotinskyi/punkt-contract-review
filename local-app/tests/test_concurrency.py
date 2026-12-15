from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from fastapi.testclient import TestClient

from app.agent import run_review
from app.main import create_app
from test_audit import BASE,create
from app.documents import parse_document


def test_parallel_reviews_have_isolated_logs_and_revisions(tmp_path):
    store,initial,kit=create(tmp_path,BASE)
    jobs=[initial]
    for i in range(1,12):
        text=BASE.replace('Поставка 30',f'Поставка {30+i}')+f'\n8. Документ проверки {i}'
        document=store.put_document(parse_document(f'{i}.txt',text.encode(),'contract'))
        jobs.append(store.create(dict(initial['request'],contract_id=document['id'])))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda job:run_review(store,None,job['id']),jobs))
    for i,job in enumerate(jobs):
        saved=store.task(job['id'])
        assert saved['status']=='completed' and saved['revision']==1
        assert [f['id'] for f in saved['result']['findings']]==(['delivery'] if i else [])
        assert all(f['contract']['document_id']==job['request']['contract_id'] for f in saved['result']['findings'])
        assert sum(log['tool']=='validate_findings' for log in store.logs(job['id']))==1
        assert not store.approved(saved)


def test_only_one_lawyer_revision_wins_and_single_delivery(tmp_path):
    app=create_app(tmp_path)
    api=TestClient(app)
    store,t,_=create(tmp_path,BASE.replace('Поставка 30','Поставка 55'))
    run_review(store,None,t['id'])
    saved=store.task(t['id'])
    path='/api/tasks/'+t['id']
    headers={'X-CSRF-Token':api.get('/api/bootstrap').json()['csrf']}
    def post(name,body):
        return api.post(path+'/'+name,headers=headers,json=body)
    def save(n):
        items=deepcopy(saved['result']['findings'])
        for item in items:item['decision']='accepted'
        return post('decisions',dict(findings=items,revision=1,lawyer_note=f'Редактор {n}')).status_code
    assert post('approve',{'revision':1}).status_code==400
    assert post('send-test',{'revision':1}).status_code==400
    assert post('decisions',{'revision':1,'findings':[]}).status_code==400
    assert api.post(path+'/approve',headers={**headers,'Origin':'https://example.org'},json={'revision':1}).status_code==403
    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(save,range(4)))==[200,400,400,400]
        assert post('send-test',{'revision':2}).status_code==400
        assert post('approve',{'revision':2}).status_code==200
        deliveries=list(pool.map(lambda _:post('send-test',{'revision':2}).json()['id'],range(8)))
    assert len(set(deliveries))==1
    with store.connect() as c:
        assert c.execute('SELECT count(*) FROM outbox').fetchone()[0]==1
