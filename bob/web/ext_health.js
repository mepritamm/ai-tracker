// Setup health is local-only; failures and their remedies are server-owned.
(function () {
  var last = [], dismissed = false;
  // Only formats the server's sweep time; the state and its text are the server's.
  function lastSweep(progress) {
    if (!progress || typeof progress.swept_at !== 'number') return '';
    var ago = Math.max(0, Date.now() / 1000 - progress.swept_at);
    var rel = ago < 60 ? 'just now' : ago < 3600 ? Math.floor(ago / 60) + ' min ago' : Math.floor(ago / 3600) + ' h ago';
    return ' (last sweep ' + rel + ')';
  }
  // The banner is the shared UI.banner primitive; the fallback keeps the
  // widget usable in the standalone harnesses that load this file alone.
  function bannerRoot() {
    if (window.UI && typeof window.UI.banner === 'function') {
      var root = window.UI.banner({kind: 'warn'});
      if (root.classList && root.classList.add) root.classList.add('setup-health');
      return root;
    }
    var fallback = document.createElement('div');
    fallback.className = 'setup-health ui-banner';
    fallback.setAttribute('data-kind', 'warn');
    fallback.setAttribute('role', 'status');
    return fallback;
  }
  function healthButton(label, onClick) {
    if (window.UI && typeof window.UI.button === 'function') {
      return window.UI.button(label, {kind: 'ghost', size: 'sm', onClick: onClick});
    }
    var el = document.createElement('button');
    el.type = 'button';
    el.textContent = label;
    el.addEventListener('click', onClick);
    return el;
  }
  function mount() {
    [document.querySelector('main > .hd'), document.querySelector('.cr-topbar')].forEach(function (header) {
      if (!header || !header.parentNode) return;
      var root = header.nextElementSibling;
      if (!root || !root.classList.contains('setup-health')) {
        root = bannerRoot();
        header.parentNode.insertBefore(root, header.nextSibling);
      }
      root.innerHTML = '';
      var items = last.filter(function (item) { return item.ok === false || item.ok === null || item.optional === true; });
      root.hidden = dismissed || !items.length;
      if (root.hidden) return;
      var heading = document.createElement('strong');
      heading.textContent = 'Setup status';
      root.appendChild(heading);
      items.forEach(function (item) {
        var row = document.createElement('div');
        if (item.neutral === true || item.optional === true || item.state === 'updating') row.className = 'setup-health-neutral';
        var text = document.createElement('span');
        text.textContent = item.title + ': ' + item.detail + lastSweep(item.progress);
        row.appendChild(text);
        if (item.fix && item.fix.kind === 'dialog') {
          row.appendChild(healthButton('Fix', function () {
            // Cross-view navigation goes through the shared seam; UI.nav
            // routes to whichever view owns Config (CR registers it).
            if (window.UI && window.UI.nav && typeof window.UI.nav.open === 'function') {
              window.UI.nav.open('config', {section: item.fix.target});
            }
          }));
        }
        if (item.fix && item.fix.kind === 'commands') {
          var box = document.createElement('div');
          box.hidden = true;
          (item.fix.items || []).forEach(function (entry) {
            var line = document.createElement('div');
            var label = document.createElement('span');
            label.textContent = entry.title || '';
            line.appendChild(label);
            if (entry.command) {
              var code = document.createElement('code');
              code.textContent = entry.command;
              line.appendChild(code);
              line.appendChild(healthButton('Copy', function () {
                if (typeof navigator !== 'undefined' && navigator.clipboard &&
                    typeof navigator.clipboard.writeText === 'function') {
                  navigator.clipboard.writeText(entry.command);
                }
              }));
            } else if (entry.dialog) {
              line.appendChild(healthButton('Fix', function () {
                if (window.UI && window.UI.nav && typeof window.UI.nav.open === 'function') {
                  window.UI.nav.open('config', {section: entry.dialog});
                }
              }));
            }
            box.appendChild(line);
          });
          row.appendChild(healthButton('Show', function () { box.hidden = !box.hidden; }));
          row.appendChild(box);
        }
        root.appendChild(row);
      });
      root.appendChild(healthButton('Dismiss', function () { dismissed = true; mount(); }));
    });
  }
  function poll() {
    fetch('/api/health', {cache: 'no-store'}).then(function (response) {
      if (!response.ok) throw new Error('unavailable');
      return response.json();
    }).then(function (data) { last = Array.isArray(data) ? data : []; mount(); }, function () { last = []; mount(); });
  }
  window.updateSetupHealth = mount;
  function start() { mount(); poll(); setInterval(poll, 60000); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
}());
