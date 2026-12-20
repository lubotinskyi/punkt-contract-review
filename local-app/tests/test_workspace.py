from copy import deepcopy
import io
import json
import time
from docx import Document
from fastapi.testclient import TestClient
import pytest

from app.agent import Toolkit
from app.documents import parse_document
from app.main import create_app
from test_audit import BASE


@pytest.fixture
def workspace(tmp_path):
    app = create_app(tmp_path)
    api = TestClient(app)
    api.headers['X-CSRF-Token'] = api.get('/api/bootstrap').json()['csrf']
    ids = api.post('/api/examples').json()['selected']
    body = {('supplier' if k=='suppliers' else k)+'_id':v for k,v in ids.items()}
    body.update(mode='demo',title='Проверка условий')
    return api, app.state.store, body


def submit(api,body):
    response=api.post('/api/tasks', json=body)
    assert response.status_code==200, response.text
    path='/api/tasks/'+response.json()['id']
    until=time.monotonic()+25
    while time.monotonic()<until:
        t=api.get(path).json()
        if t['status'] not in ('running','queued'):
            assert t['status']=='completed', t.get('error')
            return path,t
        time.sleep(.05)
    pytest.fail('Task was not completed')


def accept_first(api,path,t):
    items=deepcopy(t['result']['findings'])
    for n,item in enumerate(items):
        item['decision']='rejected' if n else 'accepted'
    items[0]['title']='Поставка в срок'
    items[0]['suggestion']='Поставщик передаёт товар за 30 дней.'
    form=dict(heading='Протокол к договору № 5',reference='Проект от 15 декабря',introduction='Предлагаем согласовать следующие изменения.',signatures=False)
    payload=dict(revision=t['revision'],findings=items,lawyer_note='Внутренняя запись юриста',protocol=form)
    response=api.post(path+'/decisions',json=payload)
    assert response.status_code==200,response.text
    return response.json()


def as_text(blob):
    return '\n'.join(p.text for p in Document(io.BytesIO(blob)).paragraphs)


def test_preview_exports_and_only_external_content_in_outbox(workspace):
    api,store,body=workspace
    path,t=submit(api,body)
    for fmt in ('docx','sheet','json'):
        assert api.get(path+'/export/'+fmt).status_code==403
    draft=api.get(path+'/preview?revision=1').json()
    assert not draft['approved'] and not draft['rows'] and draft['pending']==5
    assert '30 календарных дней' in t['result']['findings'][0]['suggestion']
    saved=accept_first(api,path,t)
    assert 'history' not in saved and not saved['approved']
    assert api.get(path+'/preview?revision=1').status_code==400
    preview=api.get(path+'/preview?revision=2').json()
    assert len(preview['rows'])==1 and not preview['approved'] and preview['rows'][0]['section']=='§ 3'
    assert api.get(path+'/export/sheet').status_code==403
    assert api.post(path+'/approve',json={'revision':2}).status_code==200
    assert api.get(path+'/export/sheet?revision=1').status_code==409
    protocol=as_text(api.get(path+'/export/docx?revision=2').content)
    internal=as_text(api.get(path+'/export/sheet').content)
    payload=api.get(path+'/export/json').json()
    assert api.post(path+'/send-test',json={'revision':2}).status_code==200
    with store.connect() as conn:
        recipient=json.loads(conn.execute('SELECT payload FROM outbox').fetchone()[0])
    assert recipient['protocol']==payload['protocol']
    assert 'Поставка в срок' in internal and 'Поставка в срок' in protocol
    assert preview['heading'] in protocol and preview['introduction'] in protocol
    assert '________________' not in protocol
    for private in ['Внутренняя запись юриста','Срок оплаты','Положение.txt']:
        assert private in internal and private not in protocol and private not in str(recipient)
    assert len(payload['result']['findings'])==5 and payload['coverage']
    approved=store.task(t['id'])
    assert store.approved(approved)
    approved['protocol']['reference']='Несогласованная редакция'
    assert not store.approved(approved)
    assert api.post(path+'/decisions',json=dict(revision=2,findings=saved['result']['findings'],
                                      protocol={'heading':'Другая редакция'})).status_code==200
    assert api.get(path+'/export/sheet').status_code==403


def test_pinned_version_and_human_confirmation(workspace):
    api,store,body=workspace
    path,t=submit(api,body)
    previous=accept_first(api,path,t)
    new=dict(body,previous_task_id=t['id'],previous_revision=2)
    assert api.post('/api/tasks',json=new).status_code==400
    assert api.post(path+'/approve',json={'revision':2}).status_code==200
    assert api.post('/api/tasks',json=new).status_code==400
    old=store.document(body['contract_id'])
    changed=old['text'].replace('60 календарных','30 календарных')
    revised=store.put_document(parse_document('Изменения.txt',changed.encode(),'contract'))
    new['contract_id']=revised['id']
    new_path,recheck=submit(api,new)
    baseline=recheck['baseline']
    assert not baseline['sources_changed'] and baseline['revision']==2
    assert len(baseline['items'])==1
    ref=baseline['items'][0]['parts'][0]
    assert ref['state']=='Текст изменён' and '30 календарных' in ref['current']['quote']
    assert '60 календарных' in ref['old']['quote']
    assert api.post(path+'/decisions',json=dict(revision=2,findings=previous['result']['findings'])).status_code==200
    assert api.get(new_path).json()['baseline']==baseline
    assert api.post('/api/tasks',json=new).status_code==400
    decisions=recheck['result']['findings']
    for f in decisions:
        f['decision']='rejected'
    assert api.post(new_path+'/decisions',json=dict(revision=1,findings=decisions,corrections={})).status_code==400
    assert api.post(new_path+'/decisions',json=dict(revision=1,findings=decisions)).status_code==200
    assert api.post(new_path+'/approve',json={'revision':2}).status_code==400
    checked={key:'fixed' for key in recheck['corrections']}
    assert api.post(new_path+'/decisions',json=dict(revision=2,findings=decisions,corrections=checked)).status_code==200
    assert api.post(new_path+'/approve',json={'revision':3}).status_code==200
    assert 'Исправлено' in as_text(api.get(new_path+'/export/sheet').content)
    assert api.get(new_path+'/export/json').json()['corrections']==checked


def test_multiple_policy_sources_and_roles(workspace):
    api,store,body=workspace
    for invalid in [body['template_id'],body['policy_id']]:
        assert api.post('/api/tasks',json=dict(body,additional_policy_ids=[invalid])).status_code==400
    extra=store.put_document(parse_document('Пределы.txt',
        '1. Срок поставки не более 20 календарных дней с даты подписания договора.'.encode(),'policy'))
    contract=store.put_document(parse_document('Текст.txt',BASE.encode(),'contract'))
    new=dict(body,contract_id=contract['id'],additional_policy_ids=[extra['id']])
    path,t=submit(api,new)
    rules={r['id']:r for r in t['result']['rule_checks']}
    assert rules['p3']['status']=='соответствует'
    assert rules['r2-p1']['status']=='расхождение' and rules['r2-p1']['basis']['document_id']==extra['id']
    assert any(f['id']=='delivery-policy2' for f in t['result']['findings'])
    assert any('Приоритет' in s for s in t['result']['limitations'])
    kit=Toolkit(store,new)
    assert any(h['document_id']==extra['id'] for h in kit.call('search_policy',{'query':'срок поставки'}))
    ref=dict(document_id=body['policy_id'],clause_id='r2-p1')
    assert kit.restore_quotes(ref)==ref
    assert api.post('/api/tasks',json=dict(new,additional_policy_ids=[extra['id']]*2)).status_code==400


def test_ambiguous_revision_match_stays_unresolved():
    from app.versions import candidate, signature
    text='Срок оплаты составляет 20 дней'
    options=[(dict(id=k,text=text),*signature(text)) for k in ('p1','p2')]
    assert candidate({'quote':text},options)['current'] is None
    assert candidate({'quote':'3. Правило о приёмке'},options)['current'] is None



def test_secondary_policy_applies_non_numeric_bans_and_acceptance(workspace):
    api,store,body=workspace
    extra=store.put_document(parse_document('Дополнение.txt',
        ('1. Одностороннее изменение цены запрещено.\n'
         '2. Договор должен содержать порядок приёмки по количеству и качеству.').encode(),'policy'))
    text=BASE.replace('Приёмка по количеству и качеству в течение 5 рабочих дней.',
                      'Поставщик вправе изменить цену в одностороннем порядке.')
    contract=store.put_document(parse_document('Изменение.txt',text.encode(),'contract'))
    _,task=submit(api,dict(body,contract_id=contract['id'],additional_policy_ids=[extra['id']]))
    issues={f['id']:f for f in task['result']['findings']}
    assert issues['change-policy2']['evidence'][0]['document_id']==extra['id']
    assert {e['document_id'] for e in issues['acceptance']['evidence']}=={body['policy_id'],extra['id']}
    assert 'количеству и качеству.' in issues['acceptance']['explanation']


def test_manual_check_is_internal_versioned_and_bound_to_clause(workspace):
    api,store,body=workspace
    path,t=submit(api,body)
    approved=accept_first(api,path,t)
    assert api.post(path+'/approve',json={'revision':2}).status_code==200
    data=dict(revision=2,findings=approved['result']['findings'])
    for invalid in ({'p999':'что-то'},{'p2':'   '}):
        assert api.post(path+'/decisions',json=dict(data,manual_checks=invalid)).status_code==400
    note='Ручная проверка руководителем отдела'
    change=dict(data,manual_checks={'p2':note})
    saved=api.post(path+'/decisions',json=change).json()
    assert not saved['approved'] and saved['revision']==3 and saved['manual_checks']=={'p2':note}
    assert api.post(path+'/decisions',json=change).status_code==400
    assert api.get(path+'/export/docx').status_code==403
    assert api.post(path+'/approve',json={'revision':3}).status_code==200
    assert note in as_text(api.get(path+'/export/sheet').content)
    assert note not in as_text(api.get(path+'/export/docx').content)
    assert api.get(path+'/export/json').json()['manual_checks']=={'p2':note}
    task=store.task(t['id'])
    task['manual_checks']['p2']='Замена'
    assert not store.approved(task)


def test_two_conflicting_dates_reach_preview_word_and_outbox_together(workspace):
    from pathlib import Path
    from app.exports import protocol_data
    api,store,body=workspace
    path=Path(__file__).parent.parent/'defense'/'two-dates.txt'
    file=store.put_document(parse_document(path.name,path.read_bytes(),'contract'))
    task,t=submit(api,dict(body,contract_id=file['id']))
    findings=t['result']['findings']
    assert len(findings)==1 and findings[0]['id'].startswith('delivery-conflict-')
    findings[0].update(decision='accepted',suggestion='Согласовать передачу партии до 15 декабря 2026 года.')
    saved=api.post(task+'/decisions',json=dict(revision=t['revision'],findings=findings,
        lawyer_note='Служебное примечание по срокам')).json()
    rev=saved['revision']
    preview=api.get(task+f'/preview?revision={rev}').json()
    [line]=preview['rows']
    assert line['section']=='§ 2 и § 8'
    assert '15 декабря' in line['original'] and '21.12' in line['original']
    assert api.post(task+'/approve',json={'revision':rev}).status_code==200
    word=as_text(api.get(task+'/export/docx').content)
    assert '§ 2 и § 8' in word and '15 декабря' in word and '21.12' in word
    for _ in range(2):
        assert api.post(task+'/send-test',json={'revision':rev}).status_code==200
    with store.connect() as conn:
        [record]=conn.execute('SELECT payload FROM outbox').fetchall()
    assert json.loads(record[0])['protocol']['rows']==[line]
    assert 'Служебное примечание' not in word+record[0]
    old=store.task(t['id'])
    old.pop('protocol_format',None)
    assert '21.12' not in protocol_data(old)['rows'][0]['original']
    assert not store.approved(old)
