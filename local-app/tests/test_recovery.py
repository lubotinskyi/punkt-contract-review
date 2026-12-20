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


def test_retry_after_parses_http_delay_and_does_not_log_response(tmp_path):
    import httpx
    import pytest
    from app.giga import GigaChat, RateLimitError, retry_seconds
    assert retry_seconds('Sat, 19 Dec 2026 18:20:05 GMT',now=1797704400)==5
    for header in ['NaN','-1','1.2','99','4'*5000,'','no header',None]:
        assert retry_seconds(header) is None
    assert retry_seconds('0')==0
    with httpx.Client(transport=httpx.MockTransport(lambda request:
            httpx.Response(429,headers={'Retry-After':'4'},text='SECRET'))) as client:
        with pytest.raises(RateLimitError) as err:
            GigaChat(tmp_path,client).request('GET','https://api.giga.chat/v1/models')
        assert err.value.delay==4 and 'SECRET' not in str(err.value)


def test_one_transient_retry_even_when_resuming(tmp_path):
    from app.giga import RateLimitError
    store,t,_=create(tmp_path,BASE,'gigachat')
    class Busy:
        attempts=0
        def response(self,*args):
            self.attempts+=1
            if self.attempts<4:
                raise RateLimitError('completions',0)
            return reply('finish_review',{'result':dict(summary='Итог',limitations=[],rule_checks=[],
                                                        reviewed_clause_ids=[],findings=[])})
    client=Busy()
    for expected in [2,3]:
        run_review(store,client,t['id'])
        saved=store.task(t['id'])
        assert saved['status']=='interrupted' and client.attempts==expected
        assert '429' in saved['error'] and saved['steps']==saved['tokens']==0
    run_review(store,client,t['id'])
    assert store.task(t['id'])['status']=='completed'
    waits=[r for r in store.logs(t['id']) if r['tool']=='retry_wait']
    assert len(waits)==1 and waits[0]['tokens']==0


def test_cancel_in_retry_pause_leaves_partial_without_charging(tmp_path):
    from app.giga import RateLimitError
    store,t,_=create(tmp_path,BASE.replace('Аванс 20','Аванс 40'),'gigachat')
    class Busy:
        attempts=0
        def response(self,*args):
            self.attempts+=1
            store.cancel(t['id'])
            raise RateLimitError('completions',10)
    client=Busy()
    run_review(store,client,t['id'])
    task=store.task(t['id'])
    assert client.attempts==1 and task['status']=='interrupted' and 'пользователем' in task['error']
    assert task['tokens']==task['steps']==0 and task['result']['findings']
    assert [r['tool'] for r in store.logs(t['id'])].count('cancelled')==1


def test_retry_gap_only_within_the_same_budget(tmp_path):
    from app.giga import RateLimitError
    store,t,kit=create(tmp_path,BASE,'gigachat')
    class Busy:
        attempts=0
        def response(self,*args):
            return reply('finish_review',{'result':dict(summary='Итог',limitations=[],rule_checks=[],
                reviewed_clause_ids=[p['id'] for p in kit.contract['clauses']][:-1],findings=[])})
        def review_gaps(self,model,packet,instructions,budget):
            self.attempts+=1
            assert list(packet['clauses'])==['p8'] and budget==t['request']['max_tokens']-25
            if self.attempts==1:
                raise RateLimitError('completions',0)
            return reply('check_clauses',dict(checks=[dict(clause_id='p8',excerpt='Приёмка по количеству и качеству',
                explanation='Указаны оба вида проверки.',status='без нового замечания',rule_id='')]))
    client=Busy()
    run_review(store,client,t['id'])
    task=store.task(t['id'])
    assert task['status']=='completed' and task['steps']==2 and task['tokens']==50
    assert client.attempts==2 and 'p8' in task['gap_notes']


def test_invalid_policy_reference_retries_only_the_related_clause(tmp_path):
    import json
    store,t,kit=create(tmp_path,BASE+'\n8. Ящики отправляются открытыми.\n9. Диспетчерский код 586-91.',
                       'gigachat','9. Все ящики должны иметь пломбу.')
    class Client:
        count=0
        def response(self,model,history,tools,instructions,budget):
            self.count+=1
            clause='p999'
            if self.count==2:
                packet=json.loads(history[0]['content'])
                assert [c['id'] for c in packet['contract_outline']]==['p9']
                assert '586-91' not in json.dumps(history,ensure_ascii=False)
                assert [t['name'] for t in tools]==['finish_review']
                assert packet['rules']['p11']['basis']['clause_id']=='p11'
                clause='p11'
            return reply('finish_review',{'result':dict(summary='Итог',limitations=[],
                reviewed_clause_ids=[p['id'] for p in kit.contract['clauses']] if self.count==1 else [],
                additional_findings=[dict(id='obligation',title='Пломбы',category='нарушение',
                    explanation='Ящики передаются открытыми.',contract=dict(clause_id='p9'),
                    evidence=[dict(document_id='policy',clause_id=clause)])],
                rule_checks=[dict(id='p11',status='расхождение',clause_id='p9',
                    explanation='Ящики должны иметь пломбу.')] if self.count==1 else [])})
    client=Client()
    run_review(store,client,t['id'])
    saved=store.task(t['id'])
    assert saved['status']=='completed',saved['error']
    assert client.count==2 and len(saved['result']['reviewed_clause_ids'])==10
    assert saved['result']['findings'][0]['evidence'][0]['clause_id']=='p11'
    logs=[l for l in store.logs(t['id']) if l['tool']=='repair_sources']
    assert logs[0]['arguments']['clauses']==['p9']
    assert '586-91' not in str(logs)


def test_live_log_records_request_before_answer_and_explains_restart(tmp_path):
    from app.storage import Store
    store,t,_=create(tmp_path,BASE,'gigachat')
    class Client:
        def response(self,*args):
            event=store.logs(t['id'])[-1]
            assert event['tool']=='llm_start' and event['arguments']['step']==1
            assert 'GigaChat' in event['result']['stage']
            assert 'Поставщик' not in str(event)
            raise ValueError('GigaChat: ошибка соединения (ReadTimeout)')
    run_review(store,Client(),t['id'])
    assert 'ReadTimeout' in store.task(t['id'])['error']
    assert [l['tool'] for l in store.logs(t['id'])][-4:]==['llm_start','llm_error','error','escalation']
    copy=store.task(t['id'])
    copy.update(status='running',stage='Повторная сверка')
    store.update(copy)
    recovered=Store(tmp_path)
    assert recovered.task(t['id'])['diagnostic']['stage']=='Повторная сверка'
    assert recovered.logs(t['id'])[-1]['tool']=='restart'
    assert recovered.logs(t['id'])[-1]['result']['action']


def test_repeated_rule_shows_printed_number_in_log_and_avoids_guessing(tmp_path):
    store,t,kit=create(tmp_path,BASE,'gigachat')
    class Client:
        def response(self,*args):
            row=dict(id='p3',clause_id='p3',status='соответствует',explanation='Срок подходит.')
            return reply('finish_review',{'result':dict(summary='Итог',limitations=[],findings=[],
                         reviewed_clause_ids=[],rule_checks=[row,row])})
    run_review(store,Client(),t['id'])
    saved=store.task(t['id'])
    assert saved['status']=='interrupted' and saved['steps']==3
    assert 'повторила § 1 положения (p3)' in saved['error']
    assert 'несколько строк' in saved['error']
    failed=[x for x in store.logs(t['id']) if x['tool']=='finish_review']
    assert len(failed)==3 and all(x['arguments']['repeated_rules']==['p3'] for x in failed)
