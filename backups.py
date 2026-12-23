"""Полные и инкрементальные копии логических записей системы."""

import hashlib
import json
import os
import re
import secrets
import tempfile
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MOSCOW = timezone(timedelta(hours=3))
NAME = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9]{6}-[a-f0-9]{8}")


def _encode(value):
    """Единое представление для сравнения записей и проверки SHA-256."""
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("Не удалось представить данные копии в формате JSON.") from exc


class Backups:
    def __init__(self, directory: Path, key: bytes):
        if not isinstance(key, bytes) or len(key) != 32:
            raise ValueError("Для резервирования нужен ключ длиной 32 байта.")
        self.directory = Path(directory)
        self.cipher = AESGCM(key)
        self.lock = RLock()
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as exc:
            raise ValueError("Каталог резервных копий недоступен.") from exc

    def _ids(self):
        try:
            return sorted(p.stem for p in self.directory.iterdir()
                          if p.suffix == ".bak" and NAME.fullmatch(p.stem))
        except OSError as exc:
            raise ValueError("Не удалось прочитать каталог резервных копий.") from exc

    def _read(self, id):
        if not isinstance(id, str) or not NAME.fullmatch(id):
            raise ValueError("Неверный идентификатор копии.")
        path = self.directory / f"{id}.bak"
        try:
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Файл копии {id} отсутствует или недоступен.")
            raw = path.read_bytes()
            # Имя связано с зашифрованным содержимым. Подмена файлов выявляется.
            data = self.cipher.decrypt(raw[:12], raw[12:], id.encode())
            return json.loads(zlib.decompress(data)), len(raw)
        except OSError as exc:
            raise ValueError(f"Ошибка чтения копии {id}.") from exc
        except (InvalidTag, ValueError, zlib.error, OverflowError) as exc:
            raise ValueError(f"Копия {id} повреждена или ключ не подходит.") from exc

    def _recover(self, id):
        """Сначала собрать цепочку, затем применить изменения от полной копии."""
        chain = []
        while True:
            part, _ = self._read(id)
            chain.append(part)
            if not part["parent"]:
                break
            if part["parent"] >= id:
                raise ValueError("Нарушена последовательность резервных копий.")
            id = part["parent"]

        state = {}
        for part in reversed(chain):
            for name in part["removed"]:
                state.pop(name, None)
            state.update(part["changes"])
            digest = hashlib.sha256(_encode(state)).hexdigest()
            if digest != part["sha256"] or len(state) != part["count"]:
                raise ValueError("Контрольная сумма или число записей не совпадает.")
        return state, dict(count=len(state), sha256=digest, depth=len(chain))

    def restore(self, id: str) -> dict:
        return self._recover(id)[0]

    def verify(self, id: str) -> dict:
        return self._recover(id)[1]

    def create(self, state: dict, incremental: bool = False) -> str:
        if not isinstance(state, dict) or not all(isinstance(k, str) for k in state):
            raise ValueError("Копия должна содержать записи со строковыми ключами.")
        with self.lock:
            ids = self._ids()
            if incremental and not ids:
                raise ValueError("Сначала создайте полную резервную копию.")
            parent = ids[-1] if incremental else ""
            base = self.restore(parent) if parent else {}
            now = datetime.now(MOSCOW)
            id = now.strftime("%Y%m%d-%H%M%S-%f-") + secrets.token_hex(4)
            if ids and id <= ids[-1]:
                raise ValueError("Проверьте системное время и повторите создание копии.")
            changes = {k: v for k, v in state.items()
                       if k not in base or _encode(base[k]) != _encode(v)}
            part = dict(parent=parent, created=now.strftime("%Y-%m-%d %H:%M:%S"),
                        changes=changes, removed=sorted(base.keys() - state.keys()),
                        count=len(state), sha256=hashlib.sha256(_encode(state)).hexdigest())
            nonce = secrets.token_bytes(12)
            data = self.cipher.encrypt(nonce, zlib.compress(_encode(part)), id.encode())
            self._write(id, nonce + data)
            return id

    def _write(self, id, data):
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as file:
                temp = Path(file.name)
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, self.directory / f"{id}.bak")
        except OSError as exc:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
            raise ValueError("Копия не записана. Проверьте права и место на диске.") from exc

    def list(self) -> list[dict]:
        """Проверить шифротекст и связи за один проход. Полная сверка — verify."""
        result, valid = [], set()
        for id in self._ids():
            row = dict(id=id, created="", kind="damaged", parent="", size=0,
                       count=0, changed=0, removed=0, error="")
            try:
                part, row["size"] = self._read(id)
                parent = part["parent"]
                row.update(created=part["created"], parent=parent, count=part["count"],
                           changed=len(part["changes"]), removed=len(part["removed"]))
                if parent and parent not in valid:
                    raise ValueError("Предыдущая копия отсутствует или повреждена.")
                row["kind"] = "incremental" if parent else "full"
                valid.add(id)
            except ValueError as exc:
                row["error"] = str(exc)
            result.append(row)
        return result[::-1]
