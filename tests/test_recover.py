from datetime import date

import pytest

from domain import initialize
from inventory import content, make_asset
from recover import recover
from storage import Store


def test_rebuild_on_new_storage(tmp_path):
    original = Store(tmp_path / 'old')
    with original.transaction() as state:
        initialize(state, 'admin', 'test-only-account', True, date(2026, 12, 23))
        token = state['user:admin']['token']
        point = original.copies.create(state)
        expected = content(state['asset:1'])
    original.engine.dispose()
    target = tmp_path / 'recovered'
    recover(original.root, point, target)
    restored = Store(target)
    with restored.transaction() as state:
        assert state['user:admin']['token'] != token
        assert content(state['asset:1']) == expected
        assert state['history'][-1]['count'] == 15
    restored.engine.dispose()
    assert (target / 'local.key').read_bytes() != (original.root / 'local.key').read_bytes()
    with pytest.raises(FileExistsError):
        recover(original.root, point, target)


def test_control_character_in_filename():
    with pytest.raises(ValueError):
        make_asset(b'x', 'bad\nname', 'Отчёты', 'ИТ', '', 'original', 'admin', date.today())
