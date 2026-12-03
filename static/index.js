/* Run page (/): upload a PDF or start a sample, then watch it run live. */
(function () {
  'use strict';
  const { h, fill, icon, api, toast, alertBox, emptyState, loadingLine, bytes, href } = App;

  let maxMb = 10;          // the server's MAX_UPLOAD_MB, read from /api/config below
  let view;
  let busy = false;        // true while a run is starting or running: one run at a time
  let readonly = false;    // DEMO_READONLY on the server: samples only, no uploads
  const runButtons = [];

  App.ready.then(() => {
    view = new App.RunView(document.getElementById('run-view'), { live: true, onSettled: () => setBusy(false) });
    setupUpload();
    loadSamples();
    App.config().then((cfg) => { // the server's MAX_UPLOAD_MB and MAX_PAGES
      if (cfg && cfg.max_upload_mb) {
        maxMb = Number(cfg.max_upload_mb);
        const pages = cfg.max_pages || 10;
        document.getElementById('dz-hint').textContent = `PDF only · up to ${maxMb} MB · up to ${pages} pages`;
      }
      if (cfg && cfg.demo_readonly) {
        readonly = true;
        document.getElementById('dz-hint').textContent = 'Run one of the sample invoices below.';
        setBusy(busy);
      }
    }).catch(() => { /* keep the default; the server still checks */ });
    // After a page refresh, carry on showing the run in the address bar (/?run=12).
    const resume = new URLSearchParams(location.search).get('run');
    if (resume) {
      setBusy(true);
      view.open(resume);
    } else {
      view.showIdle();
    }
  });

  // ---------- Starting a run ----------

  // request() posts the file or sample and resolves to {id}.
  async function start(request, onError, uploading) {
    if (busy) return;
    setBusy(true, uploading);
    hideError();
    try {
      const { id } = await request();
      setBusy(true);
      view.open(id, { fresh: true });
      history.replaceState(null, '', href('/', { run: id }));
      // The button that was pressed is now disabled, so keyboard focus moves to the run's title.
      const title = document.querySelector('#run-view h2');
      if (title) {
        title.setAttribute('tabindex', '-1');
        title.focus({ preventScroll: true });
      }
      // Bring the live view into sight: on a phone it sits under the samples, and on a
      // desktop it may be scrolled away after pressing Run on a sample far down the list.
      const box = document.getElementById('run-view').getBoundingClientRect();
      if (box.top < 0 || box.top > window.innerHeight * 0.6) {
        document.getElementById('run-view').scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    } catch (err) {
      setBusy(false);
      onError(err);
    }
  }

  function setBusy(on, uploading) {
    busy = on;
    for (const button of runButtons) {
      button.disabled = on;
      button.title = on ? 'Wait for the current run to finish' : '';
    }
    document.getElementById('choose-file').disabled = on || readonly;
    document.getElementById('dropzone').classList.toggle('is-disabled', on || readonly);
    const title = document.getElementById('dz-title');
    if (uploading) fill(title, h('span', { class: 'spinner', 'aria-hidden': 'true' }), ' ', `Uploading ${uploading}…`);
    else if (readonly) title.textContent = 'Uploads are off on this read-only demo';
    else title.textContent = on ? 'A run is in progress' : 'Drag a PDF here';
  }

  // ---------- Upload ----------

  function setupUpload() {
    const zone = document.getElementById('dropzone');
    const input = document.getElementById('file-input');
    zone.querySelector('.dz-icon').append(icon('upload', 20));

    document.getElementById('choose-file').addEventListener('click', (event) => {
      event.stopPropagation(); // the zone's own click handler would open the picker twice
      input.click();
    });
    zone.addEventListener('click', () => { if (!busy && !readonly) input.click(); });
    input.addEventListener('change', () => {
      const file = input.files[0];
      input.value = ''; // so choosing the same file again still fires "change"
      if (file) upload(file);
    });

    for (const type of ['dragenter', 'dragover']) {
      zone.addEventListener(type, (event) => {
        event.preventDefault();
        if (!busy && !readonly) zone.classList.add('is-over');
      });
    }
    zone.addEventListener('dragleave', (event) => {
      if (!zone.contains(event.relatedTarget)) zone.classList.remove('is-over');
    });
    zone.addEventListener('drop', (event) => {
      event.preventDefault();
      zone.classList.remove('is-over');
      if (busy || readonly) return;
      const files = event.dataTransfer ? [...event.dataTransfer.files] : [];
      if (files.length === 1) upload(files[0]);
      else showError(files.length ? 'Drop one PDF at a time.' : "That wasn't a file. Drag a PDF from your computer.");
    });
    // A file dropped beside the zone would make the browser open it and leave the app.
    window.addEventListener('dragover', (event) => event.preventDefault());
    window.addEventListener('drop', (event) => event.preventDefault());
  }

  function upload(file) {
    const problem = checkFile(file);
    if (problem) {
      showError(problem);
      return;
    }
    clearActiveSample(); // an upload isn't one of the samples
    const form = new FormData();
    form.append('file', file);
    start(() => api('/api/runs', { method: 'POST', form }), (err) => showError(err.message), file.name);
  }

  // Quick checks in the browser; the server checks again.
  function checkFile(file) {
    const isPdf = /\.pdf$/i.test(file.name) || file.type === 'application/pdf';
    if (!isPdf) return `“${file.name}” isn't a PDF. Invoice Desk reads PDF invoices only.`;
    if (file.size === 0) return `“${file.name}” is empty.`;
    if (file.size > maxMb * 1024 * 1024) return `“${file.name}” is ${bytes(file.size)}. The limit is ${maxMb} MB.`;
    return null;
  }

  function showError(message) {
    const box = document.getElementById('upload-error');
    fill(box, icon('warn', 16), h('span', null, message));
    box.hidden = false;
  }

  function hideError() {
    document.getElementById('upload-error').hidden = true;
  }

  // ---------- Samples ----------

  async function loadSamples() {
    const box = document.getElementById('samples');
    fill(box, loadingLine('Loading samples…'));
    try {
      const samples = (await api('/api/samples')) || [];
      runButtons.length = 0;
      if (!samples.length) {
        fill(box, emptyState({
          iconName: 'doc',
          title: 'No sample files yet',
          text: 'Run tools/make_samples.py to create them, then reload this page.',
        }));
        return;
      }
      const sorted = samples.slice().sort((a, b) => (a.order ?? 99) - (b.order ?? 99));
      const demo = sorted.filter((s) => s.group === 'demo');
      const more = sorted.filter((s) => s.group !== 'demo');
      fill(box,
        demo.length ? h('ol', { class: 'sample-list', 'aria-label': 'Demo set, in order' }, demo.map((s, i) => sampleItem(s, i + 1))) : null,
        more.length ? h('h3', { class: 'sample-group' }, 'More test files') : null,
        more.length ? h('ul', { class: 'sample-list', 'aria-label': 'More test files' }, more.map((s) => sampleItem(s))) : null);
      setBusy(busy); // new buttons pick up the current state
    } catch (err) {
      fill(box, alertBox('error', "Couldn't load the sample invoices", err.message,
        h('button', { class: 'btn btn-sm', type: 'button', onclick: loadSamples }, 'Retry')));
    }
  }

  function sampleItem(sample, step) {
    const li = h('li', { class: 'sample' });
    const run = h('button', {
      class: 'btn btn-sm', type: 'button', 'aria-label': `Run ${sample.label || sample.file}`,
      onclick: () => runSample(sample, li),
    }, icon('play', 11), 'Run');
    runButtons.push(run);
    return fill(li,
      h('span', { class: 'sample-step', 'aria-hidden': 'true' }, step ? String(step) : icon('doc', 12)),
      h('div', null,
        h('div', { class: 'sample-label' }, keepTogether(sample.label || sample.file)),
        sample.hint ? h('div', { class: 'sample-hint' }, sample.hint) : null,
        h('div', { class: 'sample-file' },
          h('a', { href: `/api/samples/${encodeURIComponent(sample.id)}/file`, download: sample.file || true, title: 'Download this PDF' },
            icon('download', 12), sample.file || 'Download'),
          sample.scan ? h('span', { class: 'tag' }, icon('scan', 11), 'Scanned') : null)),
      run);
  }

  // An invoice number such as "HOS-2210" never breaks at its hyphen when the label wraps.
  function keepTogether(text) {
    return String(text).split(/(\S+-\S+)/).map((part, i) => (i % 2 ? h('span', { class: 'nowrap' }, part) : part));
  }

  function clearActiveSample() {
    document.querySelectorAll('.sample.is-active').forEach((el) => el.classList.remove('is-active'));
  }

  function runSample(sample, li) {
    clearActiveSample();
    li.classList.add('is-active');
    start(() => api(`/api/runs/sample/${encodeURIComponent(sample.id)}`, { method: 'POST' }), (err) => toast(err.message, 'error'));
  }
})();
