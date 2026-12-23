"""SQLite для каталога и учётных записей, TinyDB для рядов наблюдений."""
import json
import os
import secrets
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import LargeBinary, String, create_engine, event, select
from sqlalchemy.orm import DeclarativeBase, Session, mapped_column
from tinydb import TinyDB
from tinydb.storages import Storage

from backups import Backups


class Base(DeclarativeBase):
    pass


class SealedRow:
    number = mapped_column(String, primary_key=True)
    data = mapped_column(LargeBinary, nullable=False)


class User(SealedRow, Base):
    __tablename__ = 'users'


class Asset(SealedRow, Base):
    __tablename__ = 'assets'


class Audit(SealedRow, Base):
    __tablename__ = 'audit'


class Settings(SealedRow, Base):
    __tablename__ = 'settings'


TABLES = {'user': User, 'asset': Asset, 'event': Audit, 'settings': Settings}


def keyring(root):
    path = root / 'local.key'
    if not path.exists():
        if (root / 'catalog.sqlite').exists() or any((root / 'backups').glob('*.bak')):
            raise RuntimeError('Верните исходный local.key из защищённого хранилища.')
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(secrets.token_bytes(96))
    keys = path.read_bytes()
    if len(keys) != 96:
        raise RuntimeError('Проверьте файл ключей local.key.')
    return keys[:32], keys[32:64], keys[64:]


def seal(cipher, name, obj):
    nonce = secrets.token_bytes(12)
    raw = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
    return nonce + cipher.encrypt(nonce, raw, name.encode())


def unseal(cipher, name, raw):
    return json.loads(cipher.decrypt(raw[:12], raw[12:], name.encode()))


class HistoryStorage(Storage):
    """Зашифрованный файл документов TinyDB с атомарной заменой."""
    def __init__(self, path, cipher):
        self.path, self.cipher = path, cipher

    def read(self):
        if self.path.exists():
            return unseal(self.cipher, 'history', self.path.read_bytes())

    def write(self, data):
        temp = self.path.with_suffix('.tmp')
        temp.write_bytes(seal(self.cipher, 'history', data))
        os.replace(temp, self.path)


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.inbox = self.root / 'inbox'
        self.inbox.mkdir(exist_ok=True)
        key, backup_key, self.secret = keyring(self.root)
        self.cipher = AESGCM(key)
        self.copies = Backups(self.root / 'backups', backup_key)
        self.lock = RLock()
        self.engine = create_engine('sqlite:///' + str(self.root / 'catalog.sqlite'))
        event.listen(self.engine, 'connect',
                     lambda db, _: db.execute('PRAGMA secure_delete=ON'))
        Base.metadata.create_all(self.engine)

    @contextmanager
    def transaction(self):
        """Один процесс. Перезаписываются только изменённые строки."""
        with self.lock, Session(self.engine) as db, db.begin():
            rows, state = {}, {}
            for prefix, model in TABLES.items():
                for row in db.scalars(select(model)):
                    key = f'{prefix}:{row.number}'
                    rows[key] = row
                    state[key] = unseal(self.cipher, key, row.data)
            # Указатель меняется в той же транзакции, что и каталог.
            pointer = state.pop('settings:series', None)
            old = self.root / (pointer or 'empty.tiny')
            if pointer and not old.is_file():
                raise ValueError('История наблюдений недоступна. Проверьте каталог данных.')
            with TinyDB(old, self.cipher, storage=HistoryStorage) as history:
                series = [dict(doc) for doc in history.all()]
            state['history'] = list(series)
            yield state
            updated = state.pop('history')
            if updated != series:
                pointer = secrets.token_hex(16) + '.tiny'
                with TinyDB(self.root / pointer, self.cipher, storage=HistoryStorage) as history:
                    history.insert_multiple(updated)
            if pointer:
                state['settings:series'] = pointer
            for key in rows.keys() - state.keys():
                db.delete(rows[key])
            for key, value in state.items():
                prefix, number = key.split(':', 1)
                if key not in rows:
                    db.add(TABLES[prefix](number=number, data=seal(self.cipher, key, value)))
                elif unseal(self.cipher, key, rows[key].data) != value:
                    rows[key].data = seal(self.cipher, key, value)
        # Не удаляем старый ряд до успешного COMMIT.
        if old.name != pointer:
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
