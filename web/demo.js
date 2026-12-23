'use strict';
const clone = (o) => JSON.parse(JSON.stringify(o)),
  Day = '2026-12-23',
  DAY = 86400000;
const ago = (d) => Math.round((Date.parse(Day) - Date.parse(d)) / DAY);
const val = (v, n = 0) =>
  Number(v)
    .toLocaleString('ru-RU', { minimumFractionDigits: n, maximumFractionDigits: n })
    .replace(/\u00a0/g, '\u202f');
const ru = (d) => d.split('-').reverse().join('.'),
  short = (d) => ru(d).slice(0, 5);
const esc = (s) =>
  String(s ?? '').replace(
    /[<>&"']/g,
    (x) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;', "'": '&#39;' })[x]
  );
const riskNames = ['Объём', 'Избыточность', 'Неактуальность', 'Ошибки качества'],
  weights = [0.15, 0.25, 0.2, 0.4];
const $ = (s) => document.querySelector(s),
  fields = ['it', 'cooling', 'other', 'total'];
const sum = (list, key) => list.reduce((v, r) => v + r[key], 0);
function analyze(input, cfg, project = true) {
  const files = input.filter((f) => !f.archived),
    flags = {},
    errs = {},
    duplicates = {},
    hashes = new Map(),
    families = new Set(),
    groups = new Map();
  let n = files.length,
    repeats = 0;
  for (const f of files) {
    flags[f.id] = [];
    errs[f.id] = {};
  }
  function flag(f, t) {
    if (!flags[f.id].includes(t)) flags[f.id].push(t);
  }
  function error(f, i, t) {
    errs[f.id][i] = t;
    flag(f, t);
  }
  for (const f of [...files].sort(
    (a, b) =>
      (b.copy_type == 'original') - (a.copy_type == 'original') ||
      b.modified.localeCompare(a.modified) ||
      a.id - b.id
  )) {
    if (hashes.has(f.sha256)) {
      duplicates[f.id] = hashes.get(f.sha256);
      flag(f, 'Дубликат');
    } else hashes.set(f.sha256, f.id);
    if (f.family && !duplicates[f.id] && f.copy_type == 'original') {
      const k = JSON.stringify([f.owner, f.category, f.family]);
      if (families.has(k)) flag(f, 'Старая версия');
      families.add(k);
    }
    if (ago(f.accessed) >= cfg.days) flag(f, 'Нет обращений');
    if (ago(f.created) >= cfg.retention[f.category]) flag(f, 'Срок истёк');
  }
  for (const f of files)
    f.readings.forEach((r, i) => {
      n++;
      const numbers = fields.map((k) => Number(r[k])),
        [it, c, o, e] = numbers;
      if (['date', ...fields].some((k) => !String(r[k] ?? '').trim())) return error(f, i, 'Пропуск');
      if (
        !/^\d{4}-\d{2}-\d{2}$/.test(r.date) ||
        !isFinite(Date.parse(r.date)) ||
        new Date(r.date).toISOString().slice(0, 10) !== r.date ||
        r.date > Day ||
        it < 0.01 ||
        e < it ||
        numbers.some((x) => !isFinite(x) || x < 0 || x > 1e9)
      )
        return error(f, i, 'Ошибка проверки');
      if (Math.abs(e - it - c - o) > 0.0100001) return error(f, i, 'Противоречие');
      if (!groups.has(r.date)) groups.set(r.date, []);
      groups.get(r.date).push({ f, i, numbers });
    });
  const daily = [];
  for (const date of [...groups.keys()].sort()) {
    const rows = groups.get(date),
      nums = rows[0].numbers;
    if (rows.some((r) => r.numbers.some((x, i) => x !== nums[i]))) {
      rows.forEach((r) => error(r.f, r.i, 'Противоречие'));
      continue;
    }
    repeats += rows.length - 1;
    let [it, cooling, other, total] = nums;
    daily.push({
      date,
      it,
      cooling,
      other,
      total,
      pue: total / it,
      cost: total * cfg.tariff,
      saved: Math.min(cooling, Math.max(0, total - it * cfg.target)),
    });
  }
  const excluded = Object.values(errs).flatMap((x) => Object.values(x)).length;
  const size = sum(files, 'size'),
    fraction = (s) => (size ? (100 * s) / size : 0);
  const marked = (f, ...a) => flags[f.id].some((t) => a.includes(t));
  const extra = (f) => marked(f, 'Дубликат', 'Старая версия'),
    stale = (f) => marked(f, 'Нет обращений', 'Срок истёк'),
    red = (f) => extra(f) || f.copy_type !== 'original';
  const candidates = files.filter((f) => extra(f) || stale(f)).sort((a, b) => b.size - a.size);
  const volumes = [
    files,
    files.filter(red),
    files.filter(stale),
    files.filter((f) => red(f) || stale(f)),
    candidates,
  ].map((l) => sum(l, 'size'));
  const risks = [
    Math.min(100, (100 * size) / (cfg.budget_gb * 1e9)),
    fraction(volumes[1]),
    fraction(volumes[2]),
    n ? (100 * excluded) / n : 0,
  ];
  const index = files.length ? 100 - risks.reduce((res, x, i) => res + x * weights[i], 0) : 0;
  const forecast =
    project && candidates.length
      ? analyze(
          files.filter((f) => !candidates.includes(f)),
          cfg,
          false
        ).index
      : index;
  const total = sum(daily, 'total'),
    it = sum(daily, 'it'),
    alerts = daily.filter((d) => d.pue > cfg.limit);
  return {
    files,
    flags,
    errs,
    duplicates,
    size,
    risks,
    index,
    forecast,
    candidates,
    volumes,
    errors: excluded,
    n,
    repeats,
    daily,
    total,
    it,
    alerts,
    pue: it ? total / it : 0,
    saving: sum(daily, 'saved'),
    cost: cfg.tariff * total,
  };
}
const fresh = () => ({ files: clone(START.base), cfg: { ...clone(START.cfg), auto: true } });
let state = fresh(),
  backups = [],
  actions = [],
  historyLog = [],
  filter = { q: '', cat: '', status: '', sort: 'id' },
  m;
const data = () => analyze(state.files, state.cfg);
function now() {
  return new Date().toLocaleTimeString('ru-RU', { timeZone: 'Europe/Moscow' });
}
function log(t) {
  actions.unshift([now(), t]);
  let a = data();
  historyLog.unshift([now(), t, a.size, a.index]);
}
function snapshot(s) {
  return Object.fromEntries([['cfg', s.cfg], ...s.files.map((f) => ['file' + f.id, f])]);
}
function recover(id) {
  let o = {};
  for (let k = id; k >= 0; k--) {
    const b = backups[k];
    if (!b) throw Error('Копия не найдена');
    o = { ...b.patch, ...o };
    if (b.full) break;
  }
  return {
    cfg: clone(o.cfg),
    files: clone(
      Object.keys(o)
        .filter((k) => k.startsWith('file'))
        .map((k) => o[k])
        .sort((a, b) => a.id - b.id)
    ),
  };
}
function backup(full) {
  const old = full ? {} : snapshot(recover(backups.length - 1)),
    base = snapshot(state);
  const patch = clone(
    Object.fromEntries(
      Object.entries(base).filter(([k, v]) => JSON.stringify(old[k]) !== JSON.stringify(v))
    )
  );
  backups.push({ full, patch, time: now(), reference: JSON.stringify(state) });
  log(full ? 'Создана полная копия' : 'Сохранены изменения');
}
function csv(a) {
  const rows = [
    ['Показатель', 'Значение'],
    ['Период', 'Учебный пример'],
    ['Энергия, кВт·ч', a.total],
    ['Стоимость, ₽', a.cost],
    ['PUE', a.pue],
    ['Порог PUE', state.cfg.limit],
    ['Тариф', state.cfg.tariff],
    ['Дней с превышением', a.alerts.length],
    ['Повторов', a.repeats],
    ['Исключено', a.errors],
    ['Активные файлы', a.files.length],
    ['Объём, байт', a.size],
    ['Индекс', a.index],
    ['Прогноз', a.forecast],
    ...riskNames.map((x, i) => [x + ' (%)', a.risks[i]]),
    [],
    ['Дата', 'ИТ', 'Охлаждение', 'Прочее', 'Всего, кВт·ч', 'PUE', 'Стоимость, ₽'],
    ...a.daily.map((d) => [d.date, d.it, d.cooling, d.other, d.total, d.pue, d.cost]),
    [],
    ['Кандидат в архив', 'Причина', 'Байт'],
    ...a.candidates.map((f) => [f.name, a.flags[f.id].join(', '), f.size]),
  ];
  return (
    '\ufeff' +
    rows
      .map((r) =>
        r
          .map((x) =>
            typeof x === 'number'
              ? String(+x.toFixed(8)).replace('.', ',')
              : '"' + String(x).replaceAll('"', '""') + '"'
          )
          .join(';')
      )
      .join('\r\n')
  );
}
if (typeof module !== 'undefined' && module.exports) {
  module.exports = { analyze, START, backup, recover, snapshot, fresh, csv };
} else startUI();
function startUI() {
  const main = $('#app');
  let toast;
  function notify(msg) {
    $('#toast').textContent = msg;
    $('#toast').hidden = false;
    clearTimeout(toast);
    toast = setTimeout(() => ($('#toast').hidden = true), 3800);
  }

  function download(name, content, type = 'text/csv;charset=utf-8') {
    const a = document.createElement('a'),
      url = URL.createObjectURL(new Blob([content], { type }));
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }
  const table = (cols, rows, cls = '') =>
    '<div class="scroll"><table class="' +
    cls +
    '"><thead><tr>' +
    cols.map((x) => '<th>' + x + '</th>').join('') +
    '</tr></thead><tbody>' +
    rows +
    '</tbody></table></div>';
  const row = (values, attr = '') =>
    '<tr ' + attr + '>' + values.map((v) => '<td>' + v + '</td>').join('') + '</tr>';
  const link = (f) => '<a href="#item/' + f.id + '">' + esc(f.name) + '</a>';
  const b = (act, label, cls = 'secondary', id = '') =>
    '<button class="' + cls + '" data-act="' + act + '" data-id="' + id + '">' + label + '</button>';
  const heading = (name, meta = '', buttons = '') =>
    `<header><div>${meta ? '<div class="kicker">' + meta + '</div>' : ''}<h1>${name}</h1></div>${buttons}</header>`;
  const panel = (title, body) =>
    `<section class="panel">${title ? '<h2>' + title + '</h2>' : ''}${body}</section>`;
  const metric = (label, v, note, href = '') =>
    `<${href ? 'a href="' + href + '"' : 'div'}><small>${label}</small><strong>${v}</strong><span>${note}</span></${href ? 'a' : 'div'}>`;
  const line = (name, v) => '<div class="line"><span>' + name + '</span><b>' + v + '</b></div>';
  const meter = (s, p, value) =>
    `<div class="meter"><div class="between"><span>${s}</span><b>${value}</b></div><div class="track"><i style="width:${p}%"></i></div></div>`;
  const status = (f) => (f.archived ? 'В архиве' : m.flags[f.id].join(', ') || 'Активен');
  function energy() {
    const a = m,
      d = a.daily,
      c = state.cfg;
    const peak = [...d].sort((x, y) => y.total - x.total)[0];
    const top = peak ? Math.ceil(peak.total / 5000) * 5000 : 1,
      step = Math.max(1, Math.ceil(d.length / 6));
    return (
      heading(
        'Энергопотребление',
        'Учебный стенд · Москва',
        '<div class="period">' +
          (d.length ? ru(d[0].date) + ' — ' + ru(d.at(-1).date) : 'Нет показаний') +
          '</div>'
      ) +
      '<div class="metrics">' +
      metric('Расход ЦОД, кВт·ч', d.length ? val(a.total) : '—', 'Учтено суток · ' + d.length) +
      metric(
        'Стоимость, ₽',
        d.length ? val(a.cost) : '—',
        'Тариф · ' + val(c.tariff, 2) + ' ₽/кВт·ч',
        '#settings'
      ) +
      metric(
        'PUE за период',
        d.length ? val(a.pue, 3) : '—',
        '<span class="' +
          (a.alerts.length ? 'red' : '') +
          '">Превышений · ' +
          a.alerts.length +
          '</span>'
      ) +
      metric(
        'Индекс экологичности',
        a.files.length ? val(a.index, 2) : '—',
        'Анализ данных',
        '#ecology'
      ) +
      '</div>' +
      (peak
        ? `<section class="panel"><div class="between"><div><h2>Суточный расход</h2><small>Полные сутки, кВт·ч</small></div><div class="key"><i></i>ИТ<i></i>Охлаждение<i></i>Прочее</div></div>
 <div class="plot"><div class="axis">${[0, 1, 2, 3, 4].map((i) => '<span style="bottom:' + i * 25 + '%">' + val((top * i) / 4) + '</span>').join('')}</div>
 <div class="bars" style="--gap:${28 / d.length}%">${d
   .map(
     (v, i) =>
       `<div tabindex="0" role="button" aria-label="${ru(v.date)}, ${val(v.total)} кВт·ч, PUE ${val(v.pue, 3)}" class="bar" data-day="${i}">${fields
         .slice(0, 3)
         .map((k) => '<div style="height:' + (100 * v[k]) / top + '%"></div>')
         .join('')}${i % step ? '' : '<small>' + short(v.date) + '</small>'}</div>`
   )
   .join('')}</div></div>
 <div class="totals">${['ИТ-оборудование', 'Охлаждение', 'Прочие системы']
   .map((name, i) => {
     const v = sum(d, fields[i]);
     return (
       '<div><small>' +
       name +
       '</small><b>' +
       val(v) +
       ' <span>· ' +
       val((100 * v) / a.total, 1) +
       ' %</span></b></div>'
     );
   })
   .join('')}</div>
 <div class="daydetail" id="detail"><span>Выберите столбец, чтобы увидеть расход за день</span><a href="#readings">Все показания</a></div></section>
 <div class="split">${panel('Контроль нагрузки', `<p>Порог PUE · ${val(c.limit, 2)}</p><p>Максимум за сутки <b>${val(peak.total)} кВт·ч</b> (${ru(peak.date)}).</p><div class="tags">${a.alerts.map((x) => '<a href="#day-' + x.date + '">' + short(x.date) + ' · ' + val(x.pue, 2) + '</a>').join('') || 'Превышений нет'}</div>`)}
 ${panel('Резерв экономии', `<p>При целевом PUE ${val(c.target, 2)}</p><strong>${val(a.saving, 2)} кВт·ч</strong><p>До ${val(a.saving * c.tariff, 2)} ₽ за период при снижении расхода на охлаждение. Оценка требует инженерной проверки.</p>`)}</div>`
        : panel(
            'Нет пригодных измерений',
            '<p>Верните выгрузку из архива или сбросьте демонстрацию.</p><a href="#catalog">Перейти в каталог</a>'
          )) +
      '<section class="panel" id="readings"><div class="between"><h2>Показания за сутки</h2><small>Повторов · ' +
      a.repeats +
      ' &nbsp; Исключено · ' +
      a.errors +
      '</small></div>' +
      table(
        ['Дата', 'ИТ', 'Охлаждение', 'Прочее', 'Всего, кВт·ч', 'PUE', 'Стоимость, ₽'],
        [...d]
          .reverse()
          .map((v) =>
            row(
              [
                ru(v.date),
                ...fields.map((k) => val(v[k], 2)),
                v.pue > c.limit ? '<b class="red">' + val(v.pue, 3) + '</b>' : val(v.pue, 3),
                val(v.cost, 2),
              ],
              'id="day-' + v.date + '"'
            )
          )
          .join(''),
        'numbers'
      ) +
      '</section><footer>Активных файлов · ' +
      a.files.length +
      ' из ' +
      state.files.length +
      ' · Изменения хранятся до перезагрузки страницы.</footer>'
    );
  }
  function ecology() {
    const a = m,
      c = state.cfg;
    const raw = a.volumes;
    const dist = ['category', 'kind', 'department']
      .map((k, i) => {
        const sums = {};
        a.files.forEach((f) => (sums[f[k]] = (sums[f[k]] || 0) + f.size));
        return (
          '<div><h3>' +
          ['По категориям', 'По типам', 'По отделам'][i] +
          '</h3>' +
          Object.entries(sums)
            .sort((x, y) => y[1] - x[1])
            .map(([k, v]) => meter(esc(k), (v * 100) / a.size, val(v)))
            .join('') +
          '</div>'
        );
      })
      .join('');
    const errs = a.files.flatMap((f) => Object.values(a.errs[f.id]));
    const tips = [
      Object.keys(a.duplicates).length &&
        'Сверьте контрольные суммы и подтвердите дубликаты перед архивированием.',
      a.volumes[2] > 0 && 'Проверьте сроки хранения и согласуйте перенос в архив.',
      a.errors && 'Сверьте ошибочные строки с исходными показаниями.',
      a.alerts.length && 'Проверьте охлаждение в дни превышения порога PUE.',
      a.size > c.budget_gb * 1e9 && 'Активные файлы превысили квоту. Проверьте копии и ранние версии.',
    ].filter(Boolean);
    return (
      heading(
        'Экология данных',
        'Активных файлов · ' + a.files.length,
        b('check', 'Проверить качество', '')
      ) +
      '<div class="metrics">' +
      metric('Индекс из 100', a.files.length ? val(a.index, 2) : '—', 'Чем выше, тем лучше') +
      metric('Объём, байт', val(a.size), 'Лимит · ' + val(c.budget_gb * 1e9)) +
      metric('К переносу, байт', val(raw[4]), 'Кандидатов · ' + a.candidates.length) +
      metric('Прогноз индекса', a.files.length ? val(a.forecast, 2) : '—', 'После переноса') +
      '</div>' +
      '<div class="split">' +
      panel(
        'Состав индекса',
        '<p>Из 100 вычитается сумма рисков с учётом весов.</p>' +
          a.risks
            .map((v, i) => meter(riskNames[i] + ' · вес ' + val(weights[i], 2), v, val(v, 2) + ' %'))
            .join('')
      ) +
      panel(
        'Рекомендации',
        '<ol>' +
          tips.map((x) => '<li>' + x + '</li>').join('') +
          '</ol>' +
          (a.candidates.length
            ? '<p>Расходы на активное хранение снизятся на ' +
              val((raw[4] / 1e9) * c.rub_gb, 9) +
              ' ₽ и ' +
              val((raw[4] * c.kwh_gb) / 1000, 6) +
              ' мВт·ч в месяц. Архив продолжит занимать место.</p>'
            : '<p>Сейчас кандидатов для переноса нет.</p>')
      ) +
      '</div>' +
      panel(
        'Объекты для проверки',
        a.candidates.length
          ? table(
              ['Файл', 'Причины', 'Байт', 'Действие'],
              a.candidates
                .map((f) =>
                  row([link(f), status(f), val(f.size), b('archive', 'В архив', 'secondary', f.id)])
                )
                .join('')
            ) +
              '<div class="actions">' +
              b('all', 'В архив все (' + a.candidates.length + ')', '') +
              '<small>Восстановить файлы можно в каталоге.</small></div>'
          : '<p>Кандидатов нет. <a href="#catalog">Открыть каталог</a></p>'
      ) +
      panel('Распределение объёма, байт', '<div class="triple">' + dist + '</div>') +
      panel(
        'Хранение за месяц',
        '<p>В объединении каждый файл учитывается один раз. Энергия хранения входит в расход ЦОД.</p>' +
          table(
            ['Группа', 'Байт', 'Стоимость, ₽', 'Энергия, кВт·ч', 'мВт·ч'],
            raw
              .map((v, i) =>
                row([
                  ['Все активные', 'Избыточные', 'Неактуальные', 'Объединение', 'К переносу'][i],
                  val(v),
                  val((v / 1e9) * c.rub_gb, 9),
                  val((v / 1e9) * c.kwh_gb, 12),
                  val((v * c.kwh_gb) / 1000, 6),
                ])
              )
              .join(''),
            'numbers'
          )
      ) +
      panel(
        'Проверка данных',
        '<p>Проверено записей вместе с карточками файлов · ' +
          a.n +
          '</p>' +
          ['Пропуск', 'Ошибка проверки', 'Противоречие']
            .map((t) => line(t, val((errs.filter((x) => x === t).length * 100) / (a.n || 1), 2) + ' %'))
            .join('') +
          line(
            'Дубликаты по объёму',
            val(
              (100 *
                sum(
                  a.files.filter((f) => a.duplicates[f.id]),
                  'size'
                )) /
                (a.size || 1),
              2
            ) + ' %'
          ) +
          line('Коэффициент сжатия', val(a.size / (sum(a.files, 'compressed') || 1), 2))
      ) +
      panel(
        'История измерений',
        table(
          ['Время МСК', 'Событие', 'Объём, байт', 'Индекс'],
          historyLog.map((h) => row([h[0], esc(h[1]), val(h[2]), val(h[3], 2)])).join('')
        )
      )
    );
  }
  function catalog() {
    const opts = (arr, v) =>
      arr
        .map(
          ([k, t]) => '<option value="' + k + '" ' + (v === k ? 'selected' : '') + '>' + t + '</option>'
        )
        .join('');
    return (
      heading(
        'Каталог',
        'Учебные данные',
        b('sample', state.files.length > 15 ? 'Пример добавлен' : 'Добавить пример CSV', 'secondary')
      ) +
      panel(
        '',
        `<div class="filter" id="filter"><label>Поиск<input type="search" name="q" placeholder="Имя, отдел, SHA-256" value="${esc(filter.q)}"></label><label>Категория<select name="cat">${opts([['', 'Все'], ...Object.keys(state.cfg.retention).map((k) => [k, k])], filter.cat)}</select></label><label>Статус<select name="status">${opts(
          [
            ['', 'Все'],
            ['active', 'Активные'],
            ['archive', 'Архив'],
            ['err', 'С ошибками'],
            ['dup', 'Дубликаты'],
          ],
          filter.status
        )}</select></label><label>Порядок<select name="sort">${opts(
          [
            ['id', 'По номеру'],
            ['name', 'По имени'],
            ['size', 'По объёму'],
          ],
          filter.sort
        )}</select></label></div>`
      ) +
      '<section class="panel catalog"><div class="between"><h2 id="count"></h2>' +
      b('clear', 'Сбросить фильтры', 'plain') +
      '</div><div id="rows"></div></section><footer>Добавить пример CSV — импорт двух учебных строк из examples/energy.csv. В полной версии можно загрузить свой файл или сканировать папку inbox.</footer>'
    );
  }
  function rows() {
    const list = state.files.filter(
      (f) =>
        (!filter.cat || filter.cat === f.category) &&
        (!filter.status ||
          {
            active: !f.archived,
            archive: f.archived,
            err: Object.keys(m.errs[f.id] || {}).length,
            dup: m.duplicates[f.id],
          }[filter.status]) &&
        [f.name, f.kind, f.owner, f.department, f.sha256, f.family]
          .join(' ')
          .toLowerCase()
          .includes(filter.q.toLowerCase().trim())
    );
    if (filter.sort === 'name') list.sort((a, b) => a.name.localeCompare(b.name));
    if (filter.sort === 'size') list.sort((a, b) => b.size - a.size);
    $('#count').textContent = 'Найдено ' + list.length + ' из ' + state.files.length;
    $('#rows').innerHTML = list.length
      ? table(
          ['Файл', 'Категория', 'Байт', 'Обращение', 'Состояние', 'Действие'],
          list
            .map((f) =>
              row([
                link(f) + '<small>№ ' + f.id + ' · ' + f.kind + '</small>',
                f.category + '<small>' + f.department + '</small>',
                val(f.size),
                ru(f.accessed),
                status(f),
                b('archive', f.archived ? 'Вернуть' : 'В архив', 'secondary', f.id),
              ])
            )
            .join('')
        )
      : '<p>Ничего не найдено. Измените условия поиска.</p>';
  }
  function item(id) {
    const f = state.files.find((x) => x.id === id);
    if (!f) return panel('Файл не найден', '<a href="#catalog">Каталог</a>');
    const dupe = m.duplicates[id];
    return (
      '<a href="#catalog">Каталог</a>' +
      heading(
        esc(f.name),
        'Объект № ' + id,
        '<div class="actions">' +
          (f.kind === 'csv' ? b('savefile', 'Скачать CSV', 'secondary', id) : '') +
          b('archive', f.archived ? 'Вернуть из архива' : 'В архив', '', id) +
          '</div>'
      ) +
      panel(
        'Паспорт объекта',
        line('Состояние', status(f)) +
          line('Владелец', f.owner) +
          line('Категория', f.category) +
          line('Подразделение', f.department) +
          line(
            'Вид копии',
            { original: 'Оригинал', backup: 'Резервная', derived: 'Производная' }[f.copy_type]
          ) +
          line('Объём, байт', val(f.size)) +
          line('Создание', ru(f.created)) +
          line('Последнее обращение', ru(f.accessed)) +
          line('SHA-256', '<code class="break">' + f.sha256 + '</code>') +
          (dupe
            ? '<div class="statusbox"><span>Совпадение с <a href="#item/' +
              dupe +
              '">объектом № ' +
              dupe +
              '</a></span>' +
              (f.confirmed ? 'Подтверждено' : b('confirm', 'Подтвердить дубль', 'secondary', id)) +
              '</div>'
            : '')
      ) +
      (f.readings.length
        ? panel(
            'Исходные показания',
            table(
              ['Запись', 'Дата', 'ИТ', 'Охлаждение', 'Прочее', 'Всего, кВт·ч', 'Проверка'],
              f.readings
                .map((r, i) =>
                  row([
                    i + 1,
                    ru(r.date),
                    ...fields.map((k) => r[k] || '—'),
                    f.archived
                      ? 'Архив'
                      : m.errs[id][i]
                        ? '<b class="red">' + m.errs[id][i] + '</b>'
                        : 'Нет ошибок',
                  ])
                )
                .join(''),
              'numbers'
            )
          )
        : panel('Первые десять строк', '<pre>' + esc(f.preview) + '</pre>'))
    );
  }
  function settings() {
    const c = state.cfg,
      inp = (k, label, v, min = '0.000000001', step = 'any', max = '1000000000') =>
        `<label>${label}<input required name="${k}" type="number" step="${step}" min="${min}" max="${max}" value="${v}"></label>`;
    return (
      heading('Правила и тарифы', 'Расчёт на 23.12.2026') +
      '<form id="rules">' +
      panel(
        'Параметры расчёта',
        '<p>Целевой PUE не должен превышать порог предупреждения.</p><div class="fields">' +
          inp('tariff', 'Электроэнергия, ₽/кВт·ч', c.tariff) +
          inp('budget_gb', 'Лимит активного объёма, ГБ', c.budget_gb) +
          inp('target', 'Целевой PUE', c.target, 1, 'any', 10) +
          inp('limit', 'Порог PUE', c.limit, 1, 'any', 10) +
          inp('rub_gb', 'Хранение, ₽/(ГБ·мес.)', c.rub_gb) +
          inp('kwh_gb', 'Энергия, кВт·ч/(ГБ·мес.)', c.kwh_gb) +
          '</div>'
      ) +
      panel(
        'Сроки хранения',
        '<div class="fields">' +
          Object.entries(c.retention)
            .map(([k, v]) => inp(k, k + ', сут.', v, 1, 1, 36500))
            .join('') +
          inp('days', 'Период без обращений, сут.', c.days, 1, 1, 36500) +
          '</div><label class="inline"><input name="auto" type="checkbox" ' +
          (c.auto ? 'checked' : '') +
          '>Автоматически помещать в архив по истечении срока</label><p>Возврат из архива выполняется в каталоге.</p><p id="validation" role="alert" class="red"></p><button>Применить правила</button>'
      ) +
      '</form>'
    );
  }
  function points() {
    return (
      heading(
        'Резервные копии',
        'Данные текущей вкладки',
        '<div class="actions">' +
          b('full', 'Полная копия', '') +
          b('incr', 'Инкрементальная') +
          '</div>'
      ) +
      panel(
        'Точки восстановления',
        '<p>В браузере хранятся учебные копии каталога и настроек. При обновлении страницы они исчезнут. Шифрование копий и проверка ключей доступны в полной версии.</p><div id="verify" role="status"></div>' +
          (backups.length
            ? table(
                ['Точка', 'Время МСК', 'Тип', 'Записей в копии', 'Действия'],
                backups
                  .map((v, i) =>
                    row([
                      '№ ' + (i + 1),
                      v.time,
                      v.full ? 'Полная' : 'Инкремент · к № ' + i,
                      Object.keys(v.patch).length,
                      '<div class="actions">' +
                        b('verify', 'Проверить', 'secondary', i) +
                        b('restore', 'Восстановить', '', i) +
                        '</div>',
                    ])
                  )
                  .reverse()
                  .join('')
              )
            : '<p>Создайте полную копию, затем измените каталог и сохраните изменения.</p>')
      )
    );
  }
  function about() {
    return (
      heading('О проекте', 'Экология данных') +
      panel(
        'Система мониторинга энергопотребления центра обработки данных коммерческого банка',
        '<p>Учебная модель ЦОД за 30 полных суток с 23 ноября по 22 декабря 2026 года. Все показания смоделированы. Данные банков и клиентов не используются.</p><p>В браузере можно проверить расход энергии и PUE, найти дубликаты и ошибки, изменить тарифы, перенести файлы в архив, проверить копии и скачать отчёт. Изменения действуют в пределах открытой страницы.</p><p>Полное приложение на Python использует Flask, SQLite и TinyDB. В нём доступны учётные записи, разграничение прав, работа с файлами и зашифрованные резервные копии.</p><a href="https://github.com/bckfv49/bank-dc-energy" target="_blank" rel="noopener noreferrer">Исходный код на GitHub</a>'
      ) +
      panel(
        'Как проверить расчёт',
        '<ol><li>Сопоставьте общий расход и расход ИТ. Их отношение за весь период даёт PUE.</li><li>В каталоге откройте <a href="#item/5">recheck.csv</a> и посмотрите, почему исключены пять строк.</li><li>Создайте полную копию. В разделе «Экология данных» переместите шесть предложенных файлов в архив. Индекс увеличится, а показания сохранятся.</li><li>Верните исходное состояние из копии или нажмите «Сбросить».</li></ol>'
      )
    );
  }
  function writeReport() {
    download('energy-report.csv', csv(data()));
    actions.unshift([now(), 'Выгружен отчёт CSV']);
    notify('Отчёт CSV сформирован');
  }
  function closeMenu() {
    $('aside').classList.remove('open');
    $('#menu').setAttribute('aria-expanded', 'false');
  }
  function render(keep = false) {
    m = data();
    const addr = location.hash.slice(1) || 'home',
      current = addr.split('/')[0];
    const view = {
      home: energy,
      ecology,
      catalog,
      settings,
      backups: points,
      audit: () =>
        heading('Журнал действий', 'Текущая вкладка') +
        panel('', table(['Время МСК', 'Событие'], actions.map((v) => row([v[0], esc(v[1])])).join(''))),
      about,
      item: () => item(+addr.split('/')[1]),
    };
    const name = Object.prototype.hasOwnProperty.call(view, current) ? current : 'home';
    for (const anchor of document.querySelectorAll('nav>a')) {
      if (anchor.getAttribute('href') === '#' + (name === 'item' ? 'catalog' : name))
        anchor.setAttribute('aria-current', 'page');
      else anchor.removeAttribute('aria-current');
    }
    main.innerHTML = view[name]();
    if (name === 'catalog') {
      rows();
      if (state.files.length > 15) $('[data-act=sample]').disabled = true;
    }
    if (name === 'backups' && !backups.length) $('[data-act=incr]').disabled = true;
    document.title = main.querySelector('h1')?.textContent + ' · Энергоучёт';
    const mark =
      /^day-\d{4}-\d{2}-\d{2}$/.test(addr) || addr === 'readings'
        ? document.getElementById(addr)
        : null;
    if (mark) {
      mark.classList.add('rowlight');
      mark.scrollIntoView({ block: 'center' });
    } else if (!keep) window.scrollTo(0, 0);
    closeMenu();
  }

  function go(hash) {
    if (location.hash === hash) render();
    else location.hash = hash;
  }
  function changeFilter(e) {
    if (e.target.closest('#filter')) {
      filter[e.target.name] = e.target.value;
      rows();
    }
  }
  main.addEventListener('input', changeFilter);
  main.addEventListener('change', changeFilter);
  function detail(bar) {
    const d = m.daily[+bar.dataset.day];
    document.querySelectorAll('.bar').forEach((x) => x.classList.toggle('selected', x === bar));
    $('#detail').innerHTML =
      '<b>' +
      ru(d.date) +
      '</b><span>' +
      val(d.total) +
      ' кВт·ч</span><span>Охлаждение · ' +
      val(d.cooling) +
      '</span><span class="' +
      (d.pue > state.cfg.limit ? 'over' : '') +
      '">PUE · ' +
      val(d.pue, 3) +
      '</span><a href="#day-' +
      d.date +
      '">К записи</a>';
  }
  main.addEventListener('mouseover', (e) => {
    const el = e.target.closest('.bar');
    if (el) detail(el);
  });
  main.addEventListener('focusin', (e) => {
    const el = e.target.closest('.bar');
    if (el) detail(el);
  });
  main.addEventListener('keydown', (e) => {
    if (e.target.closest('.bar') && ['Enter', ' '].includes(e.key)) {
      e.preventDefault();
      detail(e.target.closest('.bar'));
    }
  });
  main.addEventListener('submit', (e) => {
    e.preventDefault();
    const inputs = new FormData(e.target),
      c = clone(state.cfg);
    for (const k of Object.keys(c.retention)) c.retention[k] = +inputs.get(k);
    for (const k of Object.keys(START.cfg)) if (k !== 'retention') c[k] = +inputs.get(k);
    c.auto = inputs.has('auto');
    if (c.target > c.limit) {
      $('#validation').textContent = 'Целевой PUE выше порога предупреждения. Измените значения.';
      return;
    }
    state.cfg = c;
    if (c.auto)
      for (const f of state.files) if (ago(f.created) >= c.retention[f.category]) f.archived = true;
    log('Изменены правила. Тариф ' + val(c.tariff, 2) + ' ₽/кВт·ч');
    notify('Правила применены, показатели пересчитаны');
    go('#home');
  });
  document.addEventListener('click', (e) => {
    const el = e.target.closest('button,a,.bar');
    if (!el) return;
    if (el.id === 'menu') {
      const open = $('aside').classList.toggle('open');
      el.setAttribute('aria-expanded', String(open));
      return;
    }
    if (el.classList.contains('bar')) {
      detail(el);
      return;
    }
    const href = el.getAttribute('href');
    if (href === '#report.csv') {
      e.preventDefault();
      writeReport();
      closeMenu();
      return;
    }
    if (href && href === location.hash) {
      e.preventDefault();
      render();
      return;
    }
    const op = el.dataset.act,
      id = +el.dataset.id,
      f = state.files.find((o) => o.id === id);
    if (!op) return;
    switch (op) {
      case 'clear':
        filter = { q: '', cat: '', status: '', sort: 'id' };
        render();
        break;
      case 'check':
        log('Проверено ' + m.n + ' записей. Ошибок · ' + m.errors);
        render();
        notify('Проверено ' + m.n + ' записей. Ошибок · ' + m.errors);
        break;
      case 'confirm':
        f.confirmed = true;
        log('Подтверждён дубль № ' + id);
        render(true);
        break;
      case 'archive':
        if (f.archived && ago(f.created) >= state.cfg.retention[f.category]) {
          notify('Сначала увеличьте срок хранения в правилах.');
          break;
        }
        f.archived = !f.archived;
        log((f.archived ? 'В архиве · ' : 'Возвращён · ') + f.name);
        render(true);
        notify('Активных файлов · ' + m.files.length + '. Учтено ' + val(m.total) + ' кВт·ч');
        break;
      case 'all': {
        const count = m.candidates.length;
        if (
          !count ||
          !confirm(
            'Перенести в архив предложенные файлы (' + count + ')? Их можно вернуть из каталога.'
          )
        )
          break;
        m.candidates.forEach((o) => (o.archived = true));
        log('В архив перенесено файлов · ' + count);
        render();
        notify('Индекс · ' + val(m.index, 2) + '. Учтено ' + val(m.total) + ' кВт·ч');
        break;
      }
      case 'savefile':
        download(f.name, f.preview);
        if (!f.archived) {
          f.accessed = Day;
          log('Скачан ' + f.name);
          render(true);
        }
        break;
      case 'sample': {
        if (state.files.length > 15) break;
        state.files.push(clone(START.exampleFile));
        log('Добавлен examples/energy.csv');
        filter = { q: '', cat: '', status: '', sort: 'id' };
        go('#item/16');
        notify('Импортировано 2 строки. В расчёте ' + data().daily.length + ' суток.');
        break;
      }
      case 'full':
      case 'incr':
        if (op === 'incr' && !backups.length) break;
        backup(op === 'full');
        render();
        notify('Точка восстановления создана');
        break;
      case 'verify': {
        let depth = 1;
        while (!backups[id - depth + 1].full) depth++;
        let ok = JSON.stringify(recover(id)) === backups[id].reference;
        $('#verify').innerHTML = ok
          ? '<p class="notice">Точка № ' +
            (id + 1) +
            ' проверена. Звеньев в цепочке · ' +
            depth +
            '. Восстановленные данные совпадают с исходными.</p>'
          : '<p class="warn">Данные не совпали</p>';
        break;
      }
      case 'restore': {
        const saved = recover(id);
        if (JSON.stringify(saved) !== backups[id].reference) {
          notify('Проверка не пройдена. Текущее состояние сохранено.');
          break;
        }
        if (!confirm('Восстановить каталог и правила из точки № ' + (id + 1) + '?')) break;
        state = saved;
        log('Восстановлена точка № ' + (id + 1));
        go('#home');
        notify('Каталог и правила восстановлены');
        break;
      }
      case 'reset':
        if (
          confirm(
            'Вернуть 15 исходных файлов и начальные настройки? Учебные копии в этой вкладке будут сброшены.'
          )
        ) {
          state = fresh();
          backups = [];
          actions = [];
          historyLog = [];
          filter = { q: '', cat: '', status: '', sort: 'id' };
          log('Загружен учебный набор');
          go('#home');
          notify('Исходные данные восстановлены');
        }
        break;
    }
  });
  window.addEventListener('hashchange', () => render());
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeMenu();
  });
  log('Загружен учебный набор');
  render();
}
