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
  function mount() {
    [document.querySelector('main > .hd'), document.querySelector('.cr-topbar')].forEach(function (header) {
      if (!header || !header.parentNode) return;
      var root = header.nextElementSibling;
      if (!root || !root.classList.contains('setup-health')) {
        root = document.createElement('div');
        root.className = 'setup-health';
        root.setAttribute('role', 'status');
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
          var button = document.createElement('button');
          button.type = 'button';
          button.textContent = 'Fix';
          button.addEventListener('click', function () {
            if (window.CR && typeof window.CR.openConfigSection === 'function') {
              window.CR.openConfigSection(item.fix.target);
            }
          });
          row.appendChild(button);
        }
        root.appendChild(row);
      });
      var close = document.createElement('button');
      close.type = 'button';
      close.textContent = 'Dismiss';
      close.addEventListener('click', function () { dismissed = true; mount(); });
      root.appendChild(close);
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
