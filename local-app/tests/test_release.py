import base64
import io
import os
import time

import httpx
import pytest
from fastapi.testclient import TestClient

import launcher
from app.giga import GigaChat
from app.main import create_app
from configure_key import save_key
from release import VERSION, build_id, instance_id


def test_bootstrap_distinguishes_instances_and_stale_builds(tmp_path,monkeypatch):
    folder=tmp_path/'with spaces'
    with TestClient(create_app(folder)) as api:
        response=api.get('/api/bootstrap')
    start=response.json()
    assert start['version']==VERSION
    assert response.headers['cache-control']=='no-store'
    assert start['instance']==instance_id(folder)
    assert start['build']==build_id()
    assert start['instance']!=instance_id(tmp_path)
    assert str(folder) not in response.text
    monkeypatch.setattr(launcher.LOCAL,'open',lambda *a,**kw:io.BytesIO(response.content))
    assert launcher.boot('http://127.0.0.1:8000',(build_id(),instance_id(folder)))
    for expected in [('old',instance_id(folder)),(build_id(),instance_id(tmp_path))]:
        assert not launcher.boot('http://127.0.0.1:8000',expected,quiet=True)
        with pytest.raises(RuntimeError,match='другая версия'):
            launcher.boot('http://127.0.0.1:8000',expected)


def test_launcher_missing_or_wrong_version(tmp_path,monkeypatch):
    lock=tmp_path/'requirements.txt'
    monkeypatch.setattr(launcher,'REQUIREMENTS',lock)
    lock.write_text('# example\npytest=='+pytest.__version__+'\n',encoding='utf8')
    assert not launcher.packages_missing()
    lock.write_text('pytest==0.0.1\npunkt-absent-package==1\n',encoding='utf8')
    assert launcher.packages_missing()==['pytest','punkt-absent-package']


@pytest.mark.skipif(os.name!='nt',reason='Windows DPAPI')
def test_encrypted_key_roundtrip_with_fake_transport(tmp_path,monkeypatch):
    monkeypatch.delenv('GIGACHAT_CREDENTIALS',raising=False)
    key=base64.b64encode(b'test-account:fixture-only').decode()
    save_key(tmp_path,key)
    path=tmp_path/'private/gigachat.dpapi'
    old=path.read_bytes()
    assert key.encode() not in old and key.encode('utf-16-le').hex().encode() not in old
    with pytest.raises(ValueError):
        save_key(tmp_path,'bad-input')
    assert path.read_bytes()==old
    def auth(req):
        assert req.headers['authorization']=='Basic '+key
        return httpx.Response(200,json={'access_token':'fixture','expires_at':(time.time()+900)*1000})
    with httpx.Client(transport=httpx.MockTransport(auth)) as client:
        assert GigaChat(tmp_path,client).token()=='fixture'
        path.write_text('invalid-data',encoding='ascii')
        with pytest.raises(ValueError,match='configure_key.py'):
            GigaChat(tmp_path,client).token()
