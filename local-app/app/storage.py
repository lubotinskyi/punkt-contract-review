import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from .diagnostics import compact_log, diagnosis

def now():
    return datetime.now(timezone.utc).isoformat()

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

class Store:
    def __init__(self, root=None):
        self.root = Path(root or os.environ.get('CONTRACT_DATA_DIR', 'data')).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / 'project.sqlite3'
        with self.connect() as c:
            c.executescript('''
              PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS logs(seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, payload TEXT);
              CREATE INDEX IF NOT EXISTS logs_by_task ON logs(task_id,seq);
              CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, task_id TEXT, payload TEXT);
            ''')
            for row in c.execute("""SELECT id,payload FROM tasks
                                    WHERE json_extract(payload,'$.status') IN ('running','queued')""").fetchall():
                t=json.loads(row['payload'])
                if t['status'] in ('running','queued'):
                    t.pop('cancel_requested',None)
                    t['status']='interrupted'
                    t['error']='Приложение перезапущено. Проверку можно продолжить.'
                    stage=t.get('stage') or 'Ожидание запуска'
                    t['diagnostic']=diagnosis(t,stage,t['error'],t.get('elapsed_ms',0)/1000)
                    event=dict(at=now(),tool='restart',arguments={},result=t['diagnostic'],elapsed_ms=0,tokens=0)
                    c.execute('INSERT INTO logs(task_id,payload) VALUES(?,?)',(t['id'],json.dumps(event,ensure_ascii=False)))
                    c.execute('UPDATE tasks SET payload=? WHERE id=?',(json.dumps(t,ensure_ascii=False),t['id']))

    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.db, timeout=20)
        c.row_factory=sqlite3.Row
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def put_document(self, d):
        with self.connect() as c:
            c.execute('INSERT INTO documents VALUES(?,?)',(d['id'],json.dumps(d,ensure_ascii=False)))
        return d

    def documents(self):
        with self.connect() as c:
            return [json.loads(r['payload']) for r in c.execute('SELECT payload FROM documents ORDER BY rowid DESC')]

    def document(self,id):
        with self.connect() as c:
            r=c.execute('SELECT payload FROM documents WHERE id=?',(id,)).fetchone()
        if not r: raise ValueError('Документ не найден')
        return json.loads(r['payload'])

    def task(self,id):
        with self.connect() as c:
            r=c.execute('SELECT payload FROM tasks WHERE id=?',(id,)).fetchone()
        if not r: raise ValueError('Проверка не найдена')
        return json.loads(r['payload'])

    def tasks(self):
        with self.connect() as c:
            return [json.loads(r['payload']) for r in c.execute('SELECT payload FROM tasks ORDER BY rowid DESC')]

    def create(self,request,baseline=None):
        t={'id':uuid.uuid4().hex, 'created':now(),'request':request,'status':'queued','revision':0,
           'result':None,'approval':None,'protocol_format':2,'history':[], 'steps':0,'tokens':0,'error':None,'lawyer_note':''}
        if baseline:
            t['baseline']=baseline
            t['corrections']={item['id']:'pending' for item in baseline['items']}
        with self.connect() as c:
            c.execute('INSERT INTO tasks VALUES(?,?)',(t['id'],json.dumps(t,ensure_ascii=False)))
        return t

    def update(self,t):
        with self.connect() as c:
            c.execute('UPDATE tasks SET payload=? WHERE id=?',(json.dumps(t,ensure_ascii=False),t['id']))

    def cancel(self,id):
        def stop(task,_):
            if task['status'] not in ('running','queued'):
                raise ValueError('Остановить можно только активную проверку')
            task['cancel_requested']=True
        self.mutate(id,stop)
        self.log(id,'cancel_requested',{}, {'message':'Новые шаги остановятся после текущей операции.'})

    def checkpoint(self,t,stage,elapsed):
        # Merge a concurrent cancellation under the same SQLite write lock as the checkpoint.
        def save(current,_):
            if current.get('cancel_requested'):
                t['status']='interrupted'
                t['error']='Проверка остановлена пользователем.'
                t['diagnostic']=diagnosis(t,stage,t['error'],elapsed)
                t['approval']=None
                t.pop('cancel_requested',None)
                t['stage']='Остановлено'
            else:
                t['stage']=stage
            t['elapsed_ms']=round(elapsed*1000)
            current.clear()
            current.update(t)
        self.mutate(t['id'],save)
        if t.get('error')=='Проверка остановлена пользователем.':
            self.log(t['id'],'cancelled',{},t['diagnostic'])
            return False
        return True

    def log(self,id,tool,args,result,elapsed=0,tokens=0):
        args,result=compact_log(tool,args,result)
        payload={'at':now(),'tool':tool,'arguments':args,'result':result,'elapsed_ms':round(elapsed*1000),'tokens':tokens}
        with self.connect() as c:
            c.execute('INSERT INTO logs(task_id,payload) VALUES(?,?)',(id,json.dumps(payload,ensure_ascii=False)))

    def logs(self,id):
        with self.connect() as c:
            return [json.loads(r['payload']) for r in c.execute('SELECT payload FROM logs WHERE task_id=? ORDER BY seq',(id,))]

    def mutate(self,id,fn):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            r=c.execute('SELECT payload FROM tasks WHERE id=?',(id,)).fetchone()
            if not r: raise ValueError('Проверка не найдена')
            t=json.loads(r['payload']);fn(t,c)
            c.execute('UPDATE tasks SET payload=? WHERE id=?',(json.dumps(t,ensure_ascii=False),id))
            return t

    def approve(self,id,revision):
        def action(t,c):
            if t['status']!='completed' or not t['result']: raise ValueError('Проверка не завершена')
            if revision!=t['revision']: raise ValueError('Версия изменилась. Обновите страницу.')
            if any(f['decision']=='pending' for f in t['result']['findings']):
                raise ValueError('Примите или отклоните каждое замечание')
            if 'pending' in t.get('corrections',{}).values():
                raise ValueError('Проверьте исправления по каждой правке предыдущей версии.')
            t['approval']={'revision':revision,'digest':self.fingerprint(t),'at':now()}
        return self.mutate(id,action)

    @staticmethod
    def fingerprint(t):
        payload={'result':t['result'],'note':t['lawyer_note'],'request':t['request'],'revision':t['revision']}
        for key in ('protocol','baseline','corrections','manual_checks','gap_notes','protocol_format'):
            if key in t:
                payload[key]=t[key]
        return digest(payload)

    def approved(self,t):
        a=t.get('approval')
        return bool(a and a['revision']==t['revision'] and a['digest']==self.fingerprint(t))

    def send_test(self,id,revision,protocol=None):
        def action(t,c):
            if revision!=t['revision'] or not self.approved(t): raise ValueError('Нужно подтвердить актуальную версию протокола')
            key=digest([id,self.fingerprint(t)])
            payload={'id':key,'task_id':id,'at':now(),'destination':'Локальный тестовый ящик','result':t['result'],'lawyer_note':t['lawyer_note']}
            if protocol is not None:
                payload={'id':key,'task_id':id,'at':now(),'destination':payload['destination'],'protocol':protocol}
            c.execute('INSERT OR IGNORE INTO outbox VALUES(?,?,?)',(key,id,json.dumps(payload,ensure_ascii=False)))
            t['delivery']={'id':key,'destination':'Локальный тестовый ящик'}
        return self.mutate(id,action)
