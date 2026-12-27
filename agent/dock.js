(() => {
  const dock = document.getElementById('dock'), body = document.getElementById('dockbody');
  const toggle = document.getElementById('docktoggle'), header = document.getElementById('busy');
  if (localStorage.getItem('dock') === 'open') dock.classList.add('open');
  toggle.onclick = () => localStorage.setItem('dock', dock.classList.toggle('open') ? 'open' : 'closed');
  let wasBusy = header.childElementCount > 0;
  const add = (parent, tag, text, cls) => {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (cls) el.className = cls;
    parent.appendChild(el);
    return el;
  };
  async function refresh() {
    let s;
    try { s = await (await fetch('/status')).json(); } catch { toggle.textContent = 'Activity: agent not reachable'; return; }
    toggle.textContent = s.busy ? `Activity: ${s.percent}% · ${s.jobs[0].step}` : 'Activity (idle)';
    body.textContent = '';
    for (const j of s.jobs) {
      add(body, 'b', j.label);
      add(add(body, 'div', '', 'bar'), 'i').style.width = j.percent + '%';
      add(body, 'p', `${j.step} · ${j.percent}% · running ${j.elapsed}`, 'note');
    }
    if (s.recent.length) add(body, 'h4', 'Time taken');
    for (const r of s.recent) {
      const row = add(body, 'div', '', 'log');
      add(row, 'time', `${r.from}–${r.to}`);
      add(row, 'span', `${r.label}: ${r.took}${r.state === 'failed' ? ' (failed)' : ''}`);
    }
    if (s.events.length) add(body, 'h4', 'Log');
    for (const e of s.events) {
      const row = add(body, 'div', '', 'log');
      add(row, 'time', e.time);
      add(row, 'span', e.message);
    }
    for (const chip of document.querySelectorAll('[data-job-post]')) {
      const job = s.jobs.find(j => String(j.post_id) === chip.dataset.jobPost);
      if (job) chip.textContent = `Video creation in progress ${job.item}%`;
    }
    if (s.busy) {
      header.textContent = '';
      add(header, 'i');
      add(header, 'span', `Working on ${s.videos} video(s): ${s.percent}%`);
    } else if (wasBusy) {
      header.textContent = '';
      const a = add(header, 'a', 'Finished. Show results');
      a.href = location.href;
    }
    wasBusy = s.busy;
    setTimeout(refresh, s.busy ? 2000 : 5000);
    return true;
  }
  const run = async () => { if (!(await refresh())) setTimeout(run, 5000); };
  run();
})();
