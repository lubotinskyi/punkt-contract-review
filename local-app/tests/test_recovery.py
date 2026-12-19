from threading import Event,Thread
import time

from fastapi.testclient import TestClient
from app.agent import run_review
from app.diagnostics import safe_message
from app.main import create_app
from test_audit import BASE,create,reply


def test_cancel_after_request_records_usage_and_allows_resume(tmp_path):
    app=create_app(tmp_path)
    api=TestClient(app)
    store,t,kit=create(tmp_path,BASE,'gigachat')
    entered,go=Event(),Event()
    class Blocked:
        def response(self,*args):
            entered.set()
            assert go.wait(timeout=10)
            return reply('search_contract',{'query':'поставка'})
    worker=Thread(target=run_review,args=(store,Blocked(),t['id']))
    worker.start()
    path='/api/tasks/'+t['id']
    headers={'X-CSRF-Token':api.get('/api/bootstrap').json()['csrf']}
    try:
        assert entered.wait(timeout=30)
        assert api.post(path+'/cancel').status_code==403
        assert api.post(path+'/cancel',headers=headers).status_code==200
        assert api.post(path+'/resume',headers=headers).status_code==400
        assert api.get(path).json()['cancel_requested']
        assert api.get(path+'/export/docx').status_code==403
    finally:
        go.set()
        worker.join(timeout=8)
    saved=store.task(t['id'])
    assert saved['status']=='interrupted' and saved['steps']==1 and saved['tokens']==25
    assert saved['result'] and saved['diagnostic']['action']
    assert not any(log['tool']=='search_contract' for log in store.logs(t['id']))
    app.state.oauth.response=lambda *args:reply('finish_review',{'result':{
        'summary':'Проверка', 'limitations':[], 'reviewed_clause_ids':[p['id'] for p in kit.contract['clauses']], 'rule_checks':[], 'findings':[]}})
    assert api.post(path+'/resume',headers=headers).status_code==200
    for _ in range(250):
        saved=api.get(path).json()
        if saved['status']=='completed':break
        time.sleep(.04)
    assert saved['status']=='completed' and saved['steps']==2 and saved['tokens']==50
    assert 'diagnostic' not in saved and not saved['approved']
    assert api.post(path+'/cancel',headers=headers).status_code==400
    assert api.post(path+'/resume',headers=headers).status_code==400


def test_queue_cancellation_does_not_spend_budget(tmp_path):
    store,t,_=create(tmp_path,BASE,'gigachat')
    store.cancel(t['id'])
    run_review(store,None,t['id'])
    task=store.task(t['id'])
    assert task['status']=='interrupted' and not task['steps']
    assert [r['tool'] for r in store.logs(t['id'])]==['cancel_requested','cancelled']


def test_log_does_not_copy_entire_documents(tmp_path):
    store,t,_=create(tmp_path,BASE.replace('30 календарных','80 календарных'))
    run_review(store,None,t['id'])
    assert 'Поставка 80' not in str(store.logs(t['id']))
    assert 'fake-test' not in safe_message('HTTP 503 Authorization: Bearer fake-test')


def test_validation_error_points_to_the_clause(tmp_path):
    store,t,kit=create(tmp_path,BASE,'gigachat')
    class Invalid:
        def response(self,*args):
            return reply('finish_review',{'result':dict(summary='Итог',limitations=[],rule_checks=[],reviewed_clause_ids=[],
                findings=[dict(id='custom',title='Спорный срок',category='нарушение',explanation='Нужно уточнить срок.',
                               contract=dict(document_id=kit.contract['id'],clause_id='p3'), evidence=[])])})
    run_review(store,Invalid(),t['id'])
    result=store.task(t['id'])
    assert result['status']=='interrupted'
    assert result['diagnostic']['locations'][0]['location']=='§ 2'
    assert result['diagnostic']['stage']=='Проверка структуры и ссылок'
    assert result['diagnostic']['tokens']==75


def test_shortened_inputs_are_marked_unreviewed():
    from app.audit import pack_context
    ctx={'contract_outline':[{'text':'А'*n,'id':f'p{i}'} for i,n in enumerate([8,33000,6000])],
         'template':[dict(text='Заголовок',id='p1')]}
    assert pack_context(ctx)=={'contract_outline':['p1']}
    assert not ctx['full_contract'] and ctx['contract_outline'][1]['partial']
    assert ctx['contract_outline'][2]['text']=='А'*6000


def test_catalog_cache_does_not_repeat_network_call(tmp_path):
    from app.giga import GigaChat
    client=GigaChat(tmp_path,object())
    calls=[]
    def api(*args):
        calls.append(args)
        return {'data':[{'id':'GigaChat-3-Ultra'}]}
    client.api=api
    assert client.models()==client.models() and len(calls)==1
    client.catalog_until=0
    assert client.models() and len(calls)==2



def test_full_coverage_does_not_count_truncated_or_repeated_ids(tmp_path):
    text=BASE+'\n8. '+('Порядок осмотра. '*2050)
    store,t,kit=create(tmp_path,text,'gigachat')
    class Model:
        def response(self,*args):
            return reply('finish_review',{'result':dict(summary='Итог',limitations=[],rule_checks=[],
                reviewed_clause_ids=['p1','p1','p9'],findings=[])})
    run_review(store,Model(),t['id'])
    saved=store.task(t['id'])
    assert saved['status']=='completed'
    assert saved['result']['reviewed_clause_ids']==['p1']
    audit=next(row['result'] for row in store.logs(t['id']) if row['tool']=='review_coverage')
    assert audit['confirmed']==1 and audit['total']==9 and audit['partial']==['p9']
    assert len(audit['unconfirmed'])==8 and 'p9' in audit['unconfirmed']


def test_transport_does_not_echo_key_or_network_detail(tmp_path,monkeypatch):
    from app.giga import GigaChat
    import httpx,pytest
    monkeypatch.setenv('GIGACHAT_CREDENTIALS','fake-secret')
    def handler(request):
        raise httpx.ConnectError("network detail fake-secret")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError,match='ConnectError') as error:
            GigaChat(tmp_path,client).models()
        assert 'fake-secret' not in str(error.value)



def test_full_json_fallback_passes_the_same_gate(tmp_path):
    import json
    from app.giga import GigaChat
    store,t,kit=create(tmp_path,BASE.replace('Поставка 30','Поставка 50'),'gigachat')
    client=GigaChat(tmp_path,object())
    result=dict(summary='Итог',findings=[],rule_checks=[],limitations=[],reviewed_clause_ids=[p['id'] for p in kit.contract['clauses']])
    def respond(method,path,**kwargs):
        return {'choices':[{'message':{'content':json.dumps({'result':result})},'finish_reason':'stop'}],
                'usage':{'total_tokens':423}}
    client.api=respond
    run_review(store,client,t['id'])
    saved=store.task(t['id'])
    assert saved['status']=='completed' and saved['steps']==1
    assert [f['id'] for f in saved['result']['findings']]==['delivery']
    assert saved['result']['findings'][0]['decision']=='pending' and not store.approved(saved)
    assert next(row for row in store.logs(t['id']) if row['tool']=='llm')['result']['json_recovered']
    result['reviewed_clause_ids']=['p999']
    bad=store.create(t['request'])
    run_review(store,client,bad['id'])
    stopped=store.task(bad['id'])
    assert stopped['status']=='interrupted' and stopped['steps']==3 and not store.approved(stopped)


def test_partial_or_mixed_text_cannot_replace_validation(tmp_path):
    import json
    from app.giga import GigaChat
    client=GigaChat(tmp_path,object())
    payload=json.dumps(dict(summary='Готово',findings=[],rule_checks=[],limitations=[],reviewed_clause_ids=[]))
    for content,reason in [(payload,'length'),('Текст\n'+payload,'stop'),('{"result":{}}','stop')]:
        client.api=lambda *args,**kwargs:{'choices':[{'message':{'content':content},'finish_reason':reason}]}
        res=client.response('test',[],[dict(name='finish_review',description='final',parameters={})],'',5000)
        assert not res['json_recovered'] and not any(o.get('type')=='function_call' for o in res['output'])
