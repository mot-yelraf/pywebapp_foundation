/* Display the read-only feed and play new messages when the viewer opts in. */
(() => {
  const {api, speech, status, tr} = PWAF;
  const list = document.getElementById('announcements-list');
  if (!list) return;
  const feedStatus = document.getElementById('announcements-status');
  const controls = document.getElementById('announcement-speech');
  const auto = document.getElementById('announce-automatically');
  const read = document.getElementById('read-announcement');
  const stop = document.getElementById('stop-announcement');
  const speechStatus = document.getElementById('announcement-speech-status');
  let latest;
  let seen;
  let playing = false;
  let pending = [];

  async function playNext() {
    if (playing) return;
    playing = true;
    stop.disabled = false;
    speechStatus.hidden = true;
    try {
      while (pending.length) {
        const item = pending.shift();
        if (!await speech.speak(item.message, {language: item.language ?? undefined})) break;
      }
    } catch {
      speechStatus.hidden = false;
      status(speechStatus, tr('Announcement speech failed. Use Read latest to try again.'), true);
    } finally {
      pending = [];
      playing = false;
      stop.disabled = true;
    }
  }

  function stopPlayback() {
    pending = [];
    if (playing) speech.stop();
  }

  if (controls && speech?.available) {
    controls.hidden = false;
    auto.addEventListener('change', () => {
      if (!auto.checked) stopPlayback();
    });
    read.addEventListener('click', () => {
      pending = [latest];
      playNext();
    });
    stop.addEventListener('click', stopPlayback);
  }

  function render(items) {
    const ids = new Set(items.map(item => String(item.id)));
    for (const row of [...list.children]) {
      if (!ids.has(row.dataset.id)) row.remove();
    }
    for (const item of [...items].reverse()) {
      if (list.firstElementChild && Number(list.firstElementChild.dataset.id) >= item.id) continue;
      const row = document.createElement('li');
      row.dataset.id = item.id;
      row.textContent = item.message;
      row.dir = 'auto';
      if (item.language) row.lang = item.language;
      list.prepend(row);
    }
    list.hidden = items.length === 0;
    feedStatus.hidden = items.length > 0;
    status(feedStatus, items.length ? '' : tr('No recent announcements.'));
  }

  async function poll() {
    try {
      const items = await api('/api/announcements', {signal: AbortSignal.timeout(10000)});
      latest = items[0];
      render(items.slice(0, 5));
      if (speech?.available && controls) {
        read.disabled = !latest;
        if (seen !== undefined && auto.checked) {
          const added = items.filter(item => item.id > seen).reverse();
          if (added.length) {
            pending = [...pending, ...added].slice(-50);
            playNext();
          }
        }
      }
      seen = Math.max(seen ?? 0, latest?.id ?? 0);
    } catch {
      feedStatus.hidden = false;
      status(feedStatus, tr('Could not load announcements. Retrying…'), true);
    } finally {
      window.setTimeout(poll, 5000);
    }
  }

  window.addEventListener('pagehide', stopPlayback);
  poll();
})();
