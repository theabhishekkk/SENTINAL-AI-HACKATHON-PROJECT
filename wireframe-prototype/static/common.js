// Shared helpers for every screen.
window.esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

window.api = async (method, url, body) => {
  try {
    const res = await fetch(url, {method, headers: {'Content-Type': 'application/json'},
                                  body: body === undefined ? undefined : JSON.stringify(body)});
    const data = await res.json().catch(() => ({}));
    return res.ok ? data : {error: data.error || `Something went wrong (${res.status}).`};
  } catch (e) {
    return {error: 'Could not reach the server. Check the connection and try again.'};
  }
};

window.toast = (text) => {
  const t = document.getElementById('toast');
  if (!t) return;
  t.textContent = text;
  t.hidden = false;
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => { t.hidden = true; }, 3200);
};

window.showError = (form, text) => {
  const p = form.querySelector('.form-error');
  if (p) { p.textContent = text; p.hidden = false; } else { toast(text); }
};

document.addEventListener('DOMContentLoaded', () => {
  const pending = sessionStorage.getItem('sv-toast');
  if (pending) { sessionStorage.removeItem('sv-toast'); toast(pending); }

  // Table rows open their record.
  document.addEventListener('click', (e) => {
    const row = e.target.closest('tr[data-href]');
    if (row && !e.target.closest('a, button, input')) location.href = row.dataset.href;
  });
  document.addEventListener('keydown', (e) => {
    const row = e.target.closest && e.target.closest('tr[data-href]');
    if (row && e.key === 'Enter') location.href = row.dataset.href;
  });

  // Live search (W01, W01a): results update as the investigator types; the URL keeps the query.
  document.querySelectorAll('form[data-live]').forEach((form) => {
    const input = form.querySelector('input[type=search]');
    const clear = form.querySelector('.search-clear');
    let timer = null;
    let seq = 0;
    input.addEventListener('input', () => {
      clearTimeout(timer);
      if (clear) clear.hidden = !input.value;
      timer = setTimeout(async () => {
        const mine = ++seq;
        const url = form.action.split('?')[0] + '?' + new URLSearchParams(new FormData(form)).toString();
        const html = await fetch(url, {cache: 'no-store'}).then((r) => r.text()).catch(() => null);
        if (!html || mine !== seq) return;
        const fresh = new DOMParser().parseFromString(html, 'text/html').querySelector(form.dataset.live);
        const target = document.querySelector(form.dataset.live);
        if (fresh && target) target.innerHTML = fresh.innerHTML;
        history.replaceState(null, '', url);
      }, 250);
    });
  });

  // Install as an app (taskbar or dock): the button shows only when the browser offers it.
  let installPrompt = null;
  const installBtn = document.getElementById('install-app');
  window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); installPrompt = e; if (installBtn) installBtn.hidden = false; });
  window.addEventListener('appinstalled', () => { installPrompt = null; if (installBtn) installBtn.hidden = true; });
  if (installBtn) installBtn.onclick = async () => { if (!installPrompt) return; installPrompt.prompt(); await installPrompt.userChoice; installPrompt = null; installBtn.hidden = true; };

  // Status bar at the bottom of every screen: shows the running analysis.
  const bar = document.getElementById('statusbar');
  setInterval(async () => {
    if (document.hidden) return;
    const s = await api('GET', '/api/status');
    if (s.error) return;
    const note = document.body.dataset.statusNote;          // a screen's own state, e.g. W09
    const text = !s.url && note ? s.text.replace('Status: Ready', `Status: ${note}`) : s.text;
    bar.innerHTML = s.url ? `<span>${esc(s.text)}  ·  <a href="${esc(s.url)}">Open</a>  ·  ${esc(s.after)}</span>` : `<span>${esc(text)}</span>`;
  }, 3000);
});
