PORT ?= 8790
TUNNEL_PORT ?= 8790
JOBS ?= 4
.PHONY: help serve stop tunnel check test hooks bundle pending pending-install pending-uninstall service-install service-reinstall service-uninstall service-status

help:
	@echo "make serve | stop | tunnel | check | test | hooks | bundle | pending | pending-install | pending-uninstall | service-install | service-reinstall | service-uninstall | service-status   (PORT=$(PORT))"

serve:
	@$(if $(filter command line environment,$(origin PORT)),PORT=$(PORT) ,)python3 -m bob --serve

# stop everything: local Bob server, the authed tunnel instance, and the Cloudflare tunnel
stop:
	@for p in $(PORT) $(TUNNEL_PORT); do \
	  pid=$$(lsof -nP -iTCP:$$p -sTCP:LISTEN -t 2>/dev/null); \
	  if [ -n "$$pid" ]; then echo "Stopping :$$p (pid $$pid)"; kill $$pid; fi; \
	done
	@pkill -f "cloudflared tunnel --url http://(localhost|127.0.0.1):$(TUNNEL_PORT)" 2>/dev/null && echo "Stopped Cloudflare tunnel" || true

# public remote access — authed Bob server on TUNNEL_PORT + a free Cloudflare quick tunnel; prints the URL.
# Needs BOB_AUTH="user:pass" (the URL is public) and cloudflared (brew install cloudflared).
# The legacy TRACKER_AUTH is accepted as a fallback, same as config.env().
tunnel:
	@test -n "$${BOB_AUTH:-$$TRACKER_AUTH}" || { echo 'set BOB_AUTH="user:pass" first — the tunnel URL is public'; exit 1; }
	@command -v cloudflared >/dev/null || { echo "cloudflared not found — run: brew install cloudflared"; exit 1; }
	@pid=$$(lsof -nP -iTCP:$(TUNNEL_PORT) -sTCP:LISTEN -t 2>/dev/null); if [ -n "$$pid" ]; then kill $$pid; sleep 1; fi
	@pkill -f "cloudflared tunnel --url http://localhost:$(TUNNEL_PORT)" 2>/dev/null || true
	@BOB_AUTH="$${BOB_AUTH:-$$TRACKER_AUTH}" PORT=$(TUNNEL_PORT) HOST=127.0.0.1 nohup python3 -m bob >/tmp/bob-tunnel.log 2>&1 &
	@sleep 2
	@nohup cloudflared tunnel --url http://localhost:$(TUNNEL_PORT) >/tmp/bob-cf.log 2>&1 &
	@printf "waiting for the Cloudflare URL"; url=""; \
	for i in $$(seq 1 20); do url=$$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' /tmp/bob-cf.log 2>/dev/null | head -1); [ -n "$$url" ] && break; printf "."; sleep 2; done; echo; \
	if [ -n "$$url" ]; then echo "  -> $$url   (log in with your BOB_AUTH)"; else echo "  (no URL yet; see /tmp/bob-cf.log — this network may block Cloudflare)"; fi

# the mandatory gate — the whole suite (unit + evals + server + selfcheck smoke), one subprocess
# per tests/test_*.py module, fanned out over JOBS (default 4 -- see scripts/run_tests_parallel.py
# for why this is deliberately NOT unbounded/cpu_count()).
check test:
	@JOBS=$(JOBS) python3 scripts/run_tests_parallel.py

# install the pre-commit gate (blocks commits that fail `make check`)
hooks:
	@cp hooks/pre-commit "$$(git rev-parse --git-common-dir)/hooks/pre-commit"
	@chmod +x "$$(git rev-parse --git-common-dir)/hooks/pre-commit"
	@echo "pre-commit gate installed."

bundle:
	@python3 scripts/bundle.py

# pending-work scan: list leftovers now (mode from PENDING_CLEAN; default dry-run)
pending:
	@python3 -m bob --pending

# install / remove the per-user OS job (launchd on macOS, Task Scheduler on Windows)
pending-install:
	@python3 -m bob --pending --install-scheduler
pending-uninstall:
	@python3 -m bob --pending --uninstall-scheduler

# the dashboard as a macOS LaunchAgent (runs at login on PORT, takes over when a shell server stops)
service-install:
	@PORT=$(PORT) python3 -m bob --install-service
service-reinstall:
	@$(if $(filter command line environment,$(origin PORT)),PORT=$(PORT) ,)python3 -m bob --reinstall-service
service-uninstall:
	@python3 -m bob --uninstall-service
service-status:
	@python3 -m bob --service-status
