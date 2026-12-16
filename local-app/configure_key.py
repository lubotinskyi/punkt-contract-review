"""Store the GigaChat Authorization key for this Windows user without shell history."""
import base64
import getpass
import os
from pathlib import Path
import sys
import tempfile

from app.oauth import protect
from release import ROOT


def save_key(directory, raw):
    if os.name != 'nt':
        raise ValueError('Хранение через DPAPI доступно только в Windows. Используйте GIGACHAT_CREDENTIALS.')
    key = raw.strip()
    try:
        user, sep, password = base64.b64decode(key, validate=True).partition(b':')
        if not (user and sep and password):
            raise ValueError()
    except ValueError:
        raise ValueError('Нужен Authorization key из проекта GigaChat без префикса Basic.') from None
    plain = key.encode('utf-16-le')
    blob = protect(plain)
    if blob == plain or protect(blob, decode=True) != plain:
        raise ValueError('Проверка защиты Windows не прошла. Прежний ключ сохранён.')
    target = Path(directory) / 'private' / 'gigachat.dpapi'
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        pending = Path(out.name)
        out.write(blob.hex().encode('ascii'))
    try:
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)


def main():
    if len(sys.argv) != 1 or not sys.stdin.isatty():
        raise ValueError('Запустите configure_key.py без аргументов в окне терминала.')
    if os.environ.get('GIGACHAT_CREDENTIALS'):
        raise ValueError('Сначала уберите переменную GIGACHAT_CREDENTIALS. Она имеет приоритет над сохранённым ключом.')
    directory = Path(os.environ.get('CONTRACT_DATA_DIR') or ROOT/'data')
    if (directory/'private/gigachat.dpapi').exists() and input('Заменить текущий ключ? Введите «да» для замены. ').strip().lower()!='да':
        return
    key = getpass.getpass('Authorization key GigaChat (ввод скрыт) > ')
    save_key(directory, key)
    print('Ключ сохранён для текущего пользователя Windows. Перезапустите «Пункт» и обновите список моделей.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, EOFError, KeyboardInterrupt) as exc:
        print(str(exc) or 'Ввод отменён.', file=sys.stderr)
        raise SystemExit(1)
