"""Start a single local copy, repair incomplete installations, wait for the real server."""
import argparse
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler
import venv
import webbrowser

from release import ROOT, VERSION, build_id, instance_id

ENV_DIR = ROOT/'.venv'
PYTHON = ENV_DIR/('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
REQUIREMENTS = ROOT/'requirements-lock.txt'
LOCAL = build_opener(ProxyHandler({}))


def packages_missing():
    missing = []
    for line in REQUIREMENTS.read_text('utf8').splitlines():
        if not line or line.startswith('#'):
            continue
        name, required = line.split('==', 1)
        try:
            if importlib.metadata.version(name) == required:
                continue
        except importlib.metadata.PackageNotFoundError:
            pass
        missing.append(name)
    return missing


def boot(url, expected, *, quiet=False):
    try:
        with LOCAL.open(url+'/api/bootstrap', timeout=1.5) as response:
            info=json.loads(response.read(8192))
        if (info.get('build')==expected[0] and info.get('instance')==expected[1]
                and info.get('version')==VERSION and info.get('csrf')):
            return True
    except (OSError, ValueError, AttributeError):
        pass
    if quiet:
        return False
    raise RuntimeError(f'На {url} уже работает другая версия или программа. '
                       'Закройте её окно сервера и повторите запуск. Данные не изменены.')


def open_site(url, disabled):
    print('Пункт готов · '+url, flush=True)
    if not disabled:
        webbrowser.open_new_tab(url)


def start_server(smoke, no_browser):
    env = dict(os.environ, BIND_HOST='127.0.0.1')
    if smoke:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            env['PORT']=str(sock.getsockname()[1])
        env['GIGACHAT_CREDENTIALS']=''
        with tempfile.TemporaryDirectory(prefix='punkt-smoke-') as tmp:
            env['CONTRACT_DATA_DIR']=tmp
            return serve(env, True, True)
    return serve(env, False, no_browser)


def serve(env, smoke, no_browser):
    port=int(env.get('PORT','8000'))
    if port < 1 or port > 65535:
        raise ValueError('Недопустимый PORT')
    url='http://127.0.0.1:'+str(port)
    expected=build_id(),instance_id(env.get('CONTRACT_DATA_DIR') or ROOT/'data')
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(('127.0.0.1',port))==0:
            if smoke:
                raise RuntimeError('Тестовый порт уже занят. Повторите запуск.')
            boot(url,expected)
            open_site(url,no_browser)
            return 0
    print(f'Запуск сервера {VERSION}. Проверяем готовность…', flush=True)
    with subprocess.Popen([str(PYTHON),'-X','utf8','run.py'],cwd=ROOT,env=env) as server:
        try:
            for i in range(300):
                if server.poll() is not None:
                    raise RuntimeError('Процесс сервера завершился до запуска. Проверьте сообщение выше.')
                if boot(url, expected, quiet=True):
                    break
                if i%40 == 39:
                    print('Ждём загрузки локальных библиотек…',flush=True)
                time.sleep(.2)
            else:
                raise RuntimeError('Сервер не подтвердил готовность. Проверьте порт и базу данных.')
            open_site(url,no_browser)
            if smoke:
                return subprocess.call([str(PYTHON),'-X','utf8','tests/smoke.py',url],env=env)
            print('Для остановки нажмите Ctrl+C в этом окне.',flush=True)
            return server.wait()
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=10)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--smoke',action='store_true',help='Test a synthetic offline review in an isolated folder')
    parser.add_argument('--setup-only',action='store_true')
    parser.add_argument('--repair',action='store_true',help='Reinstall pinned dependencies in the local environment')
    args=parser.parse_args()
    os.chdir(ROOT)
    if sys.version_info[:2]!=(3,12):
        raise RuntimeError('Для запуска требуется Python 3.12.')
    if Path(sys.prefix).resolve()!=ENV_DIR.resolve():
        print('Создаём локальную среду Python 3.12…',flush=True)
        venv.create(ENV_DIR,with_pip=True)
        return subprocess.call([str(PYTHON),'-X','utf8','launcher.py',*sys.argv[1:]],cwd=ROOT)
    missing=packages_missing()
    if missing or args.repair:
        if importlib.util.find_spec('pip') is None:
            subprocess.run([str(PYTHON),'-m','ensurepip','--upgrade'],check=True)
        print(f'Устанавливаем библиотеки. Требуют обновления — {len(missing)}. '
              'Первый запуск может занять несколько минут.',flush=True)
        command=[str(PYTHON),'-m','pip','install','--disable-pip-version-check','-r',str(REQUIREMENTS)]
        if args.repair:
            command.append('--force-reinstall')
        with subprocess.Popen(command) as installation:
            start=time.monotonic()
            while installation.poll() is None:
                try:
                    installation.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    print(f'Установка продолжается · {int(time.monotonic()-start)} с. Оставьте окно открытым.',flush=True)
            if installation.returncode:
                raise RuntimeError('Не удалось установить библиотеки. Проверьте подключение и повторите start.bat --repair.')
        if packages_missing():
            raise RuntimeError('Установка не завершена. Повторите start.bat --repair.')
    if args.setup_only:
        print('Зависимости готовы.')
        return 0
    return start_server(args.smoke,args.no_browser)


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(0)
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        print('Пункт не запущен. '+str(exc), file=sys.stderr)
        raise SystemExit(1)
