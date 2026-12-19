import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from release import VERSION, build_id, instance_id
from .exports import MIME, protocol_data, protocol_word, review_sheet
from .audit import coverage_summary
from .versions import snapshot
from .storage import Store
from .giga import GigaChat
from .documents import parse_document, validate_result
from .retrieval import ENABLED
from .models import StartReview, Decisions, ReviewResult, Revision
from .agent import run_review, Toolkit

ROOT=Path(__file__).resolve().parent.parent

def create_app(data_dir=None,oauth_client=None):
    app=FastAPI(title='Пункт — проверка договоров',version=VERSION,docs_url=None,redoc_url=None)
    build=build_id()
    store=Store(data_dir);oauth=GigaChat(store.root,oauth_client)
    workers=ThreadPoolExecutor(max_workers=2,thread_name_prefix='punkt-review')
    csrf=secrets.token_urlsafe(40)
    app.state.store=store;app.state.oauth=oauth;app.state.csrf=csrf

    @app.middleware('http')
    async def local_only(request,call_next):
        host=request.headers.get('host','').split(':')[0]
        if host not in {'127.0.0.1','localhost','testserver'}:return JSONResponse({'detail':'Разрешён только локальный доступ'},400)
        if request.method not in {'GET','HEAD','OPTIONS'}:
            if not secrets.compare_digest(request.headers.get('x-csrf-token',''),csrf):return JSONResponse({'detail':'Обновите страницу: неверный CSRF token'},403)
            origin=request.headers.get('origin')
            if origin and origin not in {f'http://{request.headers.get("host")}'}:return JSONResponse({'detail':'Другой origin не разрешён'},403)
        response=await call_next(request)
        response.headers.update({'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','Cache-Control':'no-store',
                                 'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
        return response

    @app.exception_handler(ValueError)
    async def invalid(request,e):return JSONResponse({'detail':str(e)},400)

    @app.get('/')
    def home():return FileResponse(ROOT/'web/index.html')

    app.mount('/static',StaticFiles(directory=ROOT/'web'),name='static')

    @app.get('/api/bootstrap')
    def bootstrap():return {'csrf':csrf,'gigachat':{'configured':oauth.configured()},'retrieval':('Локальный поиск · MiniLM + TF-IDF') if ENABLED else 'Локальный поиск по символьным TF-IDF векторам (без нейросетевой модели)','version':VERSION,'build':build,'instance':instance_id(store.root)}

    @app.get('/api/models')
    def models():return oauth.models()

    @app.get('/api/documents')
    def documents():return [{'id':d['id'],'name':d['name'],'role':d['role'],'sha256':d['sha256'],'count':len(d['clauses']),'warnings':d.get('warnings',[])} for d in store.documents()]

    @app.get('/api/documents/{id}')
    def document(id:str):return store.document(id)

    @app.post('/api/documents')
    async def upload(file:UploadFile=File(...),role:str=Form(...)):
        data=await file.read(8*1024*1024+1)
        try:d=await run_in_threadpool(parse_document,file.filename or 'document.txt',data,role)
        except (UnicodeError,KeyError):raise ValueError('Не удалось прочитать файл. Проверьте формат и кодировку UTF-8.')
        return store.put_document(d)

    @app.post('/api/examples')
    def examples():
        manifest=json.loads((ROOT/'examples/manifest.json').read_text(encoding='utf-8'))
        existing = {(d['role'], d['sha256']): d for d in store.documents()}
        selected = {}
        for entry in manifest:
            path = ROOT / 'examples' / entry['file']
            sample = parse_document(path.name, path.read_bytes(), entry['role'])
            document = existing.get((sample['role'], sample['sha256'])) or store.put_document(sample)
            selected[sample['role']] = document['id']
        return {'ok': True, 'selected': selected}

    @app.get('/api/tasks')
    def tasks():
        result=[]
        for t in store.tasks():
            findings=(t.get('result') or {}).get('findings',[])
            result.append({k:t[k] for k in ['id','created','request','status','revision','error']} |
                          dict(approved=store.approved(t),count=len(findings),
                               accepted=sum(f['decision']=='accepted' for f in findings),
                               pending=sum(f['decision']=='pending' for f in findings)))
        return result

    @app.get('/api/tasks/{id}')
    def task(id:str):
        t=store.task(id)
        for key in ('history','validated_draft','repair','read_requests','finish_only'):
            t.pop(key,None)
        t['approved']=store.approved(t)
        if t.get('coverage'):
            t['coverage_summary']=coverage_summary(t)
        return t

    @app.post('/api/tasks')
    def start(body:StartReview):
        r=body.model_dump()
        for key,role in [('contract_id','contract'),('template_id','template'),('policy_id','policy'),('specification_id','specification'),('supplier_id','suppliers')]:
            if r.get(key) and store.document(r[key])['role']!=role:raise ValueError('Неверная роль документа: '+role)
        seen={store.document(body.policy_id)['sha256']}
        for key in body.additional_policy_ids:
            policy=store.document(key)
            if policy['role']!='policy':
                raise ValueError('Дополнительный документ должен быть положением.')
            if policy['sha256'] in seen:
                raise ValueError('Одно и то же положение выбрано дважды.')
            seen.add(policy['sha256'])
        if bool(body.previous_task_id)!=(body.previous_revision is not None):
            raise ValueError('Выберите утверждённую проверку и её версию.')
        baseline=snapshot(store,r) if body.previous_task_id else None
        if body.mode=='gigachat':
            if body.model not in {m['id'] for m in oauth.models()}:raise ValueError('Выберите доступную модель')
        t=store.create(r,baseline)
        workers.submit(run_review,store,oauth,t['id'])
        return {'id':t['id']}

    @app.post('/api/tasks/{id}/cancel')
    def cancel(id:str):
        store.cancel(id)
        return {'ok':True}

    @app.post('/api/tasks/{id}/resume')
    def resume(id:str):
        t=store.task(id)
        if t['request']['mode']=='oauth':raise ValueError('Создайте новую проверку с GigaChat')
        if t['status'] not in {'interrupted','failed'}:raise ValueError('Эту проверку нельзя продолжить')
        if t['steps']>=t['request']['max_steps'] or t['tokens']>=t['request']['max_tokens']:
            raise ValueError('Лимит исчерпан. Создайте новую проверку с большим бюджетом.')
        def queue(task,_):
            if task['status'] not in ('interrupted','failed') or task['revision']!=t['revision']:
                raise ValueError('Проверка уже запущена или изменена')
            task.update(status='queued',error=None)
            task.pop('diagnostic',None)
        store.mutate(id,queue)
        store.log(id,'resume',{}, {'message':'Проверка поставлена в очередь с сохранёнными лимитами.'})
        workers.submit(run_review,store,oauth,id)
        return {'ok':True}

    @app.get('/api/tasks/{id}/logs')
    def logs(id:str):store.task(id);return store.logs(id)

    @app.post('/api/tasks/{id}/manual')
    def manual_review(id: str, body: Revision):
        def release(task, _connection):
            if (task['status'] != 'interrupted' or task['revision'] != body.revision
                    or task['request']['mode'] != 'gigachat' or not task.get('result')):
                raise ValueError('Откройте прерванную проверку с сохранённым результатом')
            task['status'] = 'completed'
            task['result']['summary'] = 'Юрист продолжил проверку по сохранённым результатам.'
            task['result']['limitations']=[*task['result']['limitations'][:99],
                                           'Автоматическая проверка не завершена. Требуется ручной анализ условий.']
            task['error'] = None
            task.pop('diagnostic',None)
            task['approval'] = None
            task['revision'] += 1
        store.mutate(id, release)
        return {'ok': True}

    @app.post('/api/tasks/{id}/decisions')
    def decisions(id:str,body:Decisions):
        def change(t,c):
            if t['status']!='completed' or not t['result']:raise ValueError('Проверка ещё не завершена')
            if body.revision!=t['revision']:raise ValueError('Версия изменилась. Обновите страницу.')
            if {f['id'] for f in t['result']['findings']} - {f.id for f in body.findings}:
                raise ValueError('Не все замечания переданы. Отклоните лишние явно или обновите страницу.')
            result=ReviewResult.model_validate({**t['result'],'findings':[f.model_dump() for f in body.findings]})
            kit=Toolkit(store,t['request']);validation=validate_result(result,kit.docs,kit.contract)
            if not validation['valid']:raise ValueError('; '.join(validation['errors']))
            if body.manual_checks is not None:
                for key,note in body.manual_checks.items():
                    info=t.get('coverage',{}).get(key)
                    if not info or info.get('heading') or not 1<=len(note.strip())<=500:
                        raise ValueError('Укажите существующий пункт и итог ручной сверки от 1 до 500 символов.')
                t['manual_checks']={key:note.strip() for key,note in body.manual_checks.items()}
            if body.protocol is not None:
                t['protocol']=body.protocol.model_dump()
            if body.corrections is not None:
                if set(body.corrections) != set(t.get('corrections',{})):
                    raise ValueError('Список исправлений не соответствует предыдущему протоколу.')
                if t.get('baseline'):
                    t['corrections']=body.corrections
            t['result']=result.model_dump();t['lawyer_note']=body.lawyer_note;t['revision']+=1;t['approval']=None;t.pop('delivery',None)
        updated=store.mutate(id,change)
        store.log(id,'lawyer_save',{'revision':body.revision},
                  {'revision':updated['revision'],'accepted':sum(f.decision=='accepted' for f in body.findings),
                   'rejected':sum(f.decision=='rejected' for f in body.findings)})
        return task(id)

    @app.get('/api/tasks/{id}/preview')
    def preview(id:str,revision:int):
        t=store.task(id)
        if t['revision']!=revision or t['status']!='completed' or not t['result']:
            raise ValueError('Откройте актуальную сохранённую версию отчёта.')
        return {**protocol_data(t),'approved':store.approved(t),
                'pending':sum(f['decision']=='pending' for f in t['result']['findings'])}

    @app.post('/api/tasks/{id}/approve')
    def approve(id:str,body:Revision):
        t=store.approve(id,body.revision);store.log(id,'human_approval',{'revision':body.revision},{'digest':t['approval']['digest']});return {'ok':True}

    @app.post('/api/tasks/{id}/send-test')
    def send(id:str,body:Revision):
        saved=store.task(id)
        if not store.approved(saved) or saved['revision']!=body.revision:
            raise ValueError('Нужно подтвердить актуальную версию протокола')
        t=store.send_test(id,body.revision,protocol_data(saved))
        store.log(id,'test_delivery',{},t['delivery'])
        return t['delivery']

    @app.get('/api/tasks/{id}/export/{format}')
    def export(id:str,format:str,revision:int | None=None):
        t=store.task(id)
        if revision is not None and revision!=t['revision']:
            raise HTTPException(409,'Версия изменилась. Откройте проверку заново.')
        if not store.approved(t):raise HTTPException(403,'Сначала подтвердите актуальную версию')
        if format=='json':
            payload={'title':t['request']['title'],'mode':t['request']['mode'],'result':t['result'],'lawyer_note':t['lawyer_note'],'approval':t['approval']}
            payload.update(revision=t['revision'],coverage=t.get('coverage',{}),protocol=protocol_data(t),
                           manual_checks=t.get('manual_checks',{}),coverage_summary=coverage_summary(t),gap_notes=t.get('gap_notes',{}),
                           baseline=t.get('baseline'),corrections=t.get('corrections',{}))
            return Response(json.dumps(payload,ensure_ascii=False,indent=2),media_type='application/json',headers={'Content-Disposition':'attachment; filename="review.json"'})
        if format=='docx':
            name,content='protocol',protocol_word(t)
        elif format=='sheet':
            name,content='review',review_sheet(t,store)
        else:
            raise ValueError('Неизвестный формат')
        return Response(content,media_type=MIME,headers={
            'Content-Disposition':f'attachment; filename="{name}-v{t["revision"]}.docx"'})

    return app

app=create_app()
