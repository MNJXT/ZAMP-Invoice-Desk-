/* Run detail page (/runs/{id}): the recorded stages and decision of one run. Read-only:
   nothing is processed again (only a review can change it). */
(function () {
  'use strict';
  const { h, fill, emptyState, href } = App;

  App.ready.then(() => {
    const root = document.getElementById('run-view');
    const id = runIdFromUrl();
    if (!id) {
      fill(root, h('section', { class: 'card' }, emptyState({
        title: 'No run selected',
        text: 'Open a run from the dashboard to see its stages.',
        action: h('a', { class: 'btn', href: href('/dashboard') }, 'Go to the dashboard'),
      })));
      return;
    }
    document.title = `Run #${id} · Invoice Desk`;
    new App.RunView(root, { live: false }).open(id);
  });

  // "/runs/12" -> "12" (also accepts ?id=12)
  function runIdFromUrl() {
    const m = /\/runs\/([^/]+)\/?$/.exec(location.pathname);
    return m ? decodeURIComponent(m[1]) : new URLSearchParams(location.search).get('id');
  }
})();
