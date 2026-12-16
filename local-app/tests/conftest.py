"""Importing the ASGI application must never open the user's working database during pytest."""
import os
from tempfile import TemporaryDirectory

_instance = TemporaryDirectory(prefix='punkt-pytest-')
os.environ['CONTRACT_DATA_DIR'] = _instance.name
os.environ.pop('GIGACHAT_CREDENTIALS', None)
