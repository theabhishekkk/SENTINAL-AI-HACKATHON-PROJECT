// W05 Upload: one page, five states, plus the W05a discard dialog.
// Hosted demo (data-mode="demo"): images never leave the browser; only name, type, size, dimensions and SHA-256 are sent.
// Local build (data-mode="local"): each file is uploaded to the backend's staging area and checked there (P1);
// nothing is registered until the one confirm (Q13).
(() => {
  const root = document.getElementById('upload');
  if (!root) return;
  const caseId = root.dataset.case;
  const busy = root.dataset.busy;
  const local = root.dataset.mode === 'local';
  const cmp = root.dataset.compareId ? {id: root.dataset.compareId, format: root.dataset.compareFormat,
    size: Number(root.dataset.compareSize) || 0, dims: root.dataset.compareDims} : null;   // opened from W09
  const session = (crypto.randomUUID && crypto.randomUUID()) || String(Math.random()).slice(2);
  const $ = (id) => document.getElementById(id);
  const files = [];   // {key, file, url, name, type, size, width, height, sha256, decodable, status, problem, format, viewed}
  let selected = null;
  let view = 'add';   // 'add' or 'preview'
  let zoom = 1;
  let seq = 0;
  let leaveTo = root.dataset.back;

  const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
  const fmtSize = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.round(n / 1024) + ' KB');
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

  async function inspect(item) {
    if (local) {
      const form = new FormData();
      form.append('file', item.file, item.name);
      form.append('session', session);
      try {
        const res = await fetch(`/api/cases/${caseId}/staging`, {method: 'POST', body: form});
        const r = await res.json();
        if (!res.ok) throw new Error(r.error || 'Upload failed');
        Object.assign(item, {stagingId: r.staging_id, status: r.ok ? 'valid' : 'failed', problem: r.problem,
                             format: r.format, width: r.width, height: r.height, decodable: r.ok});
      } catch (e) { Object.assign(item, {status: 'failed', problem: e.message || 'Upload failed'}); }
      return;
    }
    try { item.sha256 = hex(await crypto.subtle.digest('SHA-256', await item.file.arrayBuffer())); } catch (e) { item.sha256 = ''; }
    try {
      const bmp = await createImageBitmap(item.file);
      item.width = bmp.width; item.height = bmp.height; item.decodable = true; bmp.close();
    } catch (e) { item.decodable = false; }
  }

  function unstage(f) {
    if (local && f && f.stagingId) api('DELETE', `/api/staging/${f.stagingId}`);
  }

  async function addFiles(list, replaceKey) {
    const items = [...list].map((file) => ({key: 'f' + (++seq), file, url: URL.createObjectURL(file), name: file.name,
      type: file.type, size: file.size, status: 'checking', viewed: false}));
    if (!items.length) return;
    if (replaceKey) {
      const i = files.findIndex((f) => f.key === replaceKey);
      if (files[i].url) URL.revokeObjectURL(files[i].url);
      unstage(files[i]);
      files.splice(i, 1, ...items);
      selected = items[0].key;
    } else {
      files.push(...items);
      if (view === 'add' && !$('selected-table').hidden) { render(); } else { selected = selected || items[0].key; view = 'preview'; }
    }
    render();
    await Promise.all(items.map(inspect));
    if (local) render(); else await recheck();
  }

  async function recheck() {
    const payload = files.map(({key, name, type, size, sha256, decodable}) => ({key, name, type, size, sha256, decodable}));
    const res = await api('POST', `/api/cases/${caseId}/files/check`, {files: payload});
    if (res.error) { toast(res.error); return; }
    res.results.forEach((r) => {
      const f = files.find((x) => x.key === r.key);
      if (f) { f.status = r.ok ? 'valid' : 'failed'; f.problem = r.problem; f.format = r.format; }
    });
    render();
  }

  function counts() {
    return {ready: files.filter((f) => f.status === 'valid').length, failed: files.filter((f) => f.status === 'failed').length,
            checking: files.filter((f) => f.status === 'checking').length};
  }

  function thumbState(f, allReady) {
    if (f.status === 'checking') return 'Checking…';
    if (f.status === 'failed') return `${f.problem}: Remove or Replace`;
    if (!allReady) return 'Passed';
    return f.key === selected ? 'Ready · viewing' : f.viewed ? 'Ready · viewed' : 'Ready';
  }

  function render() {
    const c = counts();
    const allReady = files.length > 0 && c.ready === files.length;
    const inPreview = view === 'preview' && files.length > 0;
    $('add-view').hidden = inPreview;
    $('preview-view').hidden = !inPreview;
    $('back-to-add').hidden = !inPreview;
    $('back-to-preview').hidden = inPreview || !files.length;
    $('confirm').hidden = !inPreview && files.length > 0;

    // Add view (state 1 empty, state 4 with selection kept)
    const kept = files.length > 0;
    $('drop-title').textContent = kept ? 'Drag and drop more images here, or Browse files' : 'Drag and drop images here';
    $('drop-or').hidden = kept;
    $('browse').hidden = kept;
    $('drop-hint').textContent = kept ? 'JPEG, PNG or WebP  ·  up to 20 MB each' : 'JPEG, PNG or WebP  ·  up to 20 MB each  ·  one or many images at once';
    $('selected-table').hidden = !kept;
    $('sel-count').textContent = files.length;
    $('sel-rows').innerHTML = files.map((f) => `<tr><td>${f.url ? `<img class="mini" src="${f.url}" alt="">` : ''}</td>
      <td>${esc(f.name)}</td><td>${fmtSize(f.size)}</td>
      <td class="${f.status}">${f.status === 'checking' ? 'Checking…' : f.status === 'valid' ? 'Passed' : esc(f.problem)}</td>
      <td><button type="button" class="link-btn" data-remove="${f.key}">Remove</button></td></tr>`).join('');

    // Preview view (states 2, 3 and 5)
    if (inPreview) {
      const f = files.find((x) => x.key === selected) || files[0];
      selected = f.key;
      f.viewed = true;
      $('preview-img').src = f.url;
      $('preview-img').alt = f.name;
      document.querySelectorAll('#stage .zoomable').forEach((im) => { im.style.transform = `scale(${zoom})`; });
      $('zoom-level').textContent = Math.round(zoom * 100) + '%';
      $('viewing').textContent = `Viewing ${files.indexOf(f) + 1} of ${files.length}`;
      const both = (earlier, now) => (cmp ? `${earlier}  |  ${now}` : now);
      $('file-name').textContent = both(cmp && cmp.id, f.name);
      $('file-type').textContent = both(cmp && (cmp.format || '—'), f.format || (f.type || 'Unknown'));
      $('file-size').textContent = both(cmp && (cmp.size ? fmtSize(cmp.size) : '—'), fmtSize(f.size));
      $('file-dims').textContent = both(cmp && (cmp.dims || '—'), f.width ? `${f.width} × ${f.height} px` : '—');
      $('file-checks').textContent = both('—', f.status === 'checking' ? 'Checking…' : f.status === 'valid' ? 'passed' : f.problem);
      if (cmp) {
        $('stage').classList.add('compare');
        $('compare-earlier').hidden = false;
        $('new-caption').hidden = false;
        $('new-caption').textContent = `${f.name}  ·  new`;
        $('details-title').textContent = 'File details  ·  earlier  |  new';
      }
      $('file-checks').className = f.status;
      $('strip').innerHTML = files.map((x) => `<button type="button" class="thumb ${x.status}${x.key === selected ? ' selected' : ''}" data-key="${x.key}">
        <img src="${x.url}" alt=""><span class="thumb-name">${esc(x.name)}</span><span class="thumb-state">${esc(thumbState(x, allReady))}</span></button>`).join('');
    }

    // Bottom bar and helper line
    let summary = 'No images added yet';
    let helper = '';
    if (files.length && !inPreview) summary = `${plural(files.length, 'image')} selected`;
    else if (files.length && !allReady) {
      summary = [plural(files.length, 'image'), c.ready && `${c.ready} passed`, c.checking && `${c.checking} checking`,
                 c.failed && `${c.failed} need${c.failed === 1 ? 's' : ''} attention`].filter(Boolean).join('  ·  ');
      helper = 'Remove or replace the file with a problem, and wait for checks to finish';
    } else if (allReady) {
      summary = `${plural(files.length, 'image')} ready  ·  opening each one is optional`;
      helper = busy ? `${busy} is being analysed (${root.dataset.busyProgress}). These images start when it finishes; Evidence IDs are assigned now.`
                    : 'Confirm gives every image its Evidence ID and SHA-256; originals stay unchanged';
    }
    $('summary').textContent = summary;
    $('helper').textContent = inPreview ? helper : '';
    const btn = $('confirm');
    btn.disabled = !allReady;
    btn.textContent = files.length > 1 || allReady ? `Confirm ${plural(files.length, 'image')} and ${busy ? 'queue' : 'start'} analysis`
                                                    : `Confirm and ${busy ? 'queue' : 'start'} analysis`;
    if ($('req-full')) { $('req-full').hidden = inPreview; $('req-compact').hidden = !inPreview; }
    $('upload-intro').textContent = !files.length
      ? 'Add one or more images. Each file is checked as soon as you add it, and the preview opens on this page.'
      : !inPreview ? `${plural(files.length, 'image')} selected  ·  add more here; the preview has no add button`
      : allReady ? `${plural(files.length, 'image')} ready  ·  open any image to check it, or confirm them all straight away`
      : `${plural(files.length, 'image')} added  ·  each file is checked as soon as it is added`;
  }

  function remove(key) {
    const i = files.findIndex((x) => x.key === key);
    if (i < 0) return;
    if (files[i].url) URL.revokeObjectURL(files[i].url);
    unstage(files[i]);
    files.splice(i, 1);
    if (selected === key) selected = files[0] && files[0].key;
    if (!files.length) view = 'add';
    files.length && !local ? recheck() : render();
  }

  // W05a: leaving with images selected but not confirmed asks first.
  function askDiscard(href) {
    leaveTo = href;
    $('discard-title').textContent = `Discard ${plural(files.length, 'image')}?`;
    $('discard-list').innerHTML = files.map((f) => `<li><img class="mini" src="${f.url}" alt=""><span>${esc(f.name)}</span>
      <small>${f.status === 'valid' ? 'Ready' : f.status === 'checking' ? 'Checking…' : esc(f.problem)}</small></li>`).join('');
    $('discard').hidden = false;
  }
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[href]');
    if (!a || !files.length || a.closest('#discard') || a.closest('#upload')) return;
    e.preventDefault();
    askDiscard(a.href);
  });
  $('cancel').onclick = () => (files.length ? askDiscard(root.dataset.back) : (location.href = root.dataset.back));
  $('keep-adding').onclick = $('discard-x').onclick = () => { $('discard').hidden = true; };
  $('discard-go').onclick = () => { files.forEach(unstage); files.length = 0; location.href = leaveTo; };

  $('file-input').addEventListener('change', (e) => { addFiles(e.target.files); e.target.value = ''; });
  const dz = $('dropzone');
  dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('over'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('over'));
  dz.addEventListener('drop', (e) => { e.preventDefault(); dz.classList.remove('over'); addFiles(e.dataTransfer.files); });
  $('sel-rows').addEventListener('click', (e) => { const k = e.target.dataset.remove; if (k) remove(k); });
  $('strip').addEventListener('click', (e) => { const t = e.target.closest('[data-key]'); if (t) { selected = t.dataset.key; zoom = 1; render(); } });
  $('back-to-add').onclick = () => { view = 'add'; render(); };
  $('back-to-preview').onclick = () => { view = 'preview'; render(); };
  $('zoom-in').onclick = () => { zoom = Math.min(4, zoom * 1.25); render(); };
  $('zoom-out').onclick = () => { zoom = Math.max(0.25, zoom / 1.25); render(); };
  $('zoom-fit').onclick = () => { zoom = 1; render(); };
  $('remove-file').onclick = () => remove(selected);
  $('replace-file').onclick = () => $('replace-input').click();
  $('replace-input').addEventListener('change', (e) => { addFiles(e.target.files, selected); e.target.value = ''; });
  $('confirm').onclick = async () => {
    const btn = $('confirm');
    btn.disabled = true;
    const payload = local
      ? {staging_ids: files.map((f) => f.stagingId), requested_for: root.dataset.requestedFor || null}
      : {files: files.map(({name, type, size, width, height, sha256}) => ({name, type, size, width, height, sha256}))};
    const res = await api('POST', `/api/cases/${caseId}/confirm`, payload);
    if (res.error) {           // BU-06: nothing was saved; say why and keep the images here for Confirm again
      const box = $('save-error');
      box.textContent = res.error.startsWith('Nothing was saved') ? res.error : `Nothing was saved: ${res.error}`;
      box.hidden = false;
      btn.disabled = false;
      $('summary').textContent = `Not saved  ·  your ${plural(files.length, 'image')} ${files.length === 1 ? 'is' : 'are'} still here`;
      box.scrollIntoView({block: 'nearest'});
      return;
    }
    files.length = 0;
    sessionStorage.setItem('sv-toast', `${plural(res.evidence_ids.length, 'Evidence ID')} assigned` + (res.queued ? '  ·  analysis queued' : ''));
    location.href = res.url;
  };
  render();
})();
