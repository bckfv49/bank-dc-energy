import hashlib
import zlib
from datetime import date

import pytest

from analytics import DEFAULTS, analyze, parse_csv
from demo import generate

TODAY = date(2026, 12, 23)


@pytest.fixture(scope='module')
def files():
    return [dict(id=i, **obj) for i, obj in enumerate(generate(TODAY), 1)]


def test_reproducible_catalog(files):
    for obj in files:
        assert len(obj['content']) == obj['size']
        assert hashlib.sha256(obj['content']).hexdigest() == obj['sha256']
        assert len(zlib.compress(obj['content'])) == obj['compressed']
        if obj['kind'] == 'csv':
            assert parse_csv(obj['content']) == obj['readings']
    r = analyze(files, DEFAULTS, TODAY)
    assert r['count'] == 15 and r['size'] == 1_823_221
    assert r['duplicates'] == {2: 1, 7: 6}
    assert [k for k, v in r['flags'].items() if 'Старая версия' in v] == [13, 14]
    for key in ('by_kind', 'by_category', 'by_department'):
        assert sum(r[key].values()) == r['size']
    assert r['quality_n'] == 60 and r['risks']['quality'] == pytest.approx(100 * 5 / 60)
    assert r['index'] == pytest.approx(74.94963157)
    assert r['projected_index'] == pytest.approx(91.13288109)
    assert r['waste']['size'] == 998_278
    assert r['savings']['size'] == 939_238 and len(r['candidates']) == 6
    assert r['savings']['kwh'] == pytest.approx(0.000000939238)


def test_energy_balance(files):
    energy = analyze(files, DEFAULTS, TODAY)['energy']
    assert (energy['days'], energy['repeats'], energy['excluded']) == (30, 10, 5)
    assert energy['total'] == energy['it'] + energy['cooling'] + energy['other'] == 546_585
    assert energy['pue'] == pytest.approx(546585 / 371385)
    assert energy['cost'] == 3_826_095 and energy['alerts'] == 5
    assert energy['peak'] == 21819 and energy['peak_date'] == '2026-12-14'
    assert energy['saving_kwh'] == pytest.approx(45_215.25)
    assert energy['saving_rub'] == pytest.approx(316_506.75)


def test_weighted_pue_and_cooling_cap(files):
    rows = parse_csv(b'date,it,cooling,other,total\n2026-12-20,100,10,90,200\n'
                     b'2026-12-21,900,60,30,990\n')
    e = analyze([dict(files[0], readings=rows)], dict(DEFAULTS, limit=1.1), TODAY)['energy']
    assert e['pue'] == 1.19
    assert e['alerts'] == 1 and e['saving_kwh'] == 10


def test_conflicting_days_discarded_regardless_of_order(files):
    first = files[0]['readings'][0]
    second = dict(first, it=float(first['it']) + 1, total=float(first['total']) + 1)
    for values in ([first, first, second], [second, first, first]):
        r = analyze([dict(files[0], readings=values)], DEFAULTS, TODAY)
        assert r['energy']['days'] == 0 and r['energy']['excluded'] == 3
        assert r['anomaly_pct'] == 75


def test_archive_and_retention_boundary(files):
    obj = files[5]  # 149 суток от создания, 124 суток без доступа
    settings = dict(DEFAULTS, retention={'Журналы': 149}, days=124)
    r = analyze([obj, dict(files[0], archived=True)], settings, TODAY)
    assert r['expired_pct'] == r['dark_pct'] == 100
    assert r['savings']['size'] == r['size'] == obj['size']
    assert r['avg_age'] == r['max_age'] == 149
    assert not r['energy']['days']
    assert not analyze([], settings, TODAY)['count']


def test_missing_metadata_and_bad_rows(files):
    row = files[0]['readings'][0]
    rows = [dict(row, it=x) for x in ('', 'nan', 'inf', '-4', '0', 'восемь')]
    rows += [dict(row, date='2030-02-01'), dict(row, date='2026-02-30')]
    r = analyze([dict(files[0], owner='', readings=rows)], DEFAULTS, TODAY)
    assert r['energy']['excluded'] == len(rows) and r['risks']['quality'] == 100
    assert r['missing_pct'] == pytest.approx(200 / 9)


@pytest.mark.parametrize('bad', [
    b'', b'\xff', b'date,it,other,total\n2026-12-01,3,1,4',
    b'date,it,cooling,other,total\n2026-12-01,3,1,1,5,0',
])
def test_bad_structure(bad):
    with pytest.raises(ValueError):
        parse_csv(bad)


def test_rejected_rows_are_traceable():
    from datetime import date
    from demo import generate
    from analytics import analyze, DEFAULTS
    today = date(2026, 12, 23)
    items = [dict(id=i, **o) for i, o in enumerate(generate(today), 1)]
    verdict = analyze(items, DEFAULTS, today)
    assert [(e['id'], e['row']) for e in verdict['errors']] == [(5, i) for i in range(1, 6)]
    assert verdict['errors'][0]['reason'] == 'Пропуск'
