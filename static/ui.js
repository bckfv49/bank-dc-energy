const menu = document.getElementById('menu');
menu?.addEventListener('click', () => {
  const active = document.querySelector('aside').classList.toggle('open');
  menu.setAttribute('aria-expanded', String(active));
  menu.textContent = active ? 'Закрыть' : 'Меню';
});
document.getElementById('back')?.addEventListener('click', () => history.back());
document.addEventListener('submit', event => {
  const btn = event.submitter;
  if (btn?.dataset.ask && !window.confirm(btn.dataset.ask)) {
    event.preventDefault();
    return;
  }
  if (btn) {
    btn.setAttribute('aria-busy', 'true');
    btn.classList.add('waiting');
    setTimeout(() => btn.classList.remove('waiting'), 2500);
  }
});
