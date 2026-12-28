# Deploying SLMesh Guard on one GPU VM

One machine runs everything: the gateway, the background worker, the dashboard, Postgres, Redis, SLMesh core
(on the GPU) and Caddy for HTTPS. Plan about an hour the first time.

## 0. What you need

| Thing | Notes |
|---|---|
| A VM with one NVIDIA GPU | Ubuntu 22.04 or 24.04, 8 vCPU / 32 GB RAM / 100 GB disk is comfortable. The GPU is for SLMesh core only; the wrapper needs none. |
| A domain name | An `A` record pointing at the VM, for example `guard.example.com`. |
| Ports 80 and 443 open | Nothing else. Postgres, Redis, the gateway and core are never published (`docker-compose.prod.yml` removes their ports). |
| The SLMesh core image | Built or pulled from the core repo (name `slmesh-core`, port 8000, contract v1). Until it exists, skip `docker-compose.real.yml` and the mock core runs instead, which is fine for a trial but is **not** a real guard. |

## 1. Install the basics

```bash
# Docker engine + compose plugin: https://docs.docker.com/engine/install/ubuntu/
# NVIDIA driver, then the container toolkit so Docker can see the GPU:
#   https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html
sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi    # should list your GPU
```

## 2. Get the code and write `.env`

```bash
git clone <your repo url> slmesh-guard && cd slmesh-guard
git checkout <the release tag or branch you tested>

python3 -m venv .venv && . .venv/bin/activate && pip install -q cryptography
cat > .env <<ENV
GUARD_DOMAIN=guard.example.com
GUARD_ADMIN_TOKEN=$(openssl rand -hex 24)
SLMESH_SERVICE_TOKEN=$(openssl rand -hex 24)
POSTGRES_PASSWORD=$(openssl rand -hex 24)
GUARD_MASTER_KEY=$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')
ENV
chmod 600 .env
```

* **Back up `.env` somewhere safe and separate.** Without `GUARD_MASTER_KEY` the stored provider keys can't be decrypted.
* `.env` is in `.gitignore`. Never commit it.
* `GUARD_API_KEY_ROLE` is `agent` in production: an API key can only be used by agents (proxy calls). People manage the workspace by signing in.

## 3. Start it

```bash
docker compose -f docker-compose.yml -f docker-compose.real.yml -f docker-compose.prod.yml up -d --build
docker compose ps          # every service should be "healthy" or "running"
curl -s https://guard.example.com/health            # {"status":"ok",...}
```

Check the guard model is the real one, not the mock: sign in (step 4) and open **Overview → Guard model**; the live
version should be your core's version, and `CONTRACT_TARGET=http://localhost:8000 CONTRACT_TOKEN=$SLMESH_SERVICE_TOKEN pytest tests/contract`
(run from inside the compose network, or temporarily publish port 8000 on localhost) should pass.

## 4. Create the first workspace and owner

```bash
curl -s -X POST https://guard.example.com/admin/tenants \
  -H "Authorization: Bearer $GUARD_ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"Acme Support","owner_email":"you@acme.com","owner_password":"a long passphrase"}'
```

The reply contains the workspace's first **agent API key** (shown once). Open `https://guard.example.com`, sign in with
the owner account, then in **Team** add reviewers and viewers. In **Setup** store the OpenAI/Anthropic key (encrypted),
and point agents at `https://guard.example.com` with the API key (see the snippets on Setup).

## 5. Day-two operations

**Backups.** Everything lives in the Postgres volume. A nightly dump is enough to start:

```bash
docker compose exec -T postgres pg_dump -U guard guard | gzip > /backups/guard-$(date +%F).sql.gz
```

Test a restore once (`gunzip -c file | docker compose exec -T postgres psql -U guard guard` into an empty database).

**Upgrades.** `git pull`, rebuild, restart: `docker compose -f … up -d --build`. The gateway runs database migrations on
start (several replicas are safe: one migrates, the others wait). Roll back by checking out the old tag; migrations only add.

**Rotating the master key.** Put the new key in `GUARD_MASTER_KEY` and the old one in `GUARD_MASTER_KEY_OLD`, restart,
run `docker compose exec gateway python -m guard.admin rotate-master-key`, then delete `GUARD_MASTER_KEY_OLD`.

**Retention and deletion.** Each workspace sets its own retention (Data & privacy, default 90 days); the worker purges
daily. Owners can delete a workspace's data there too.

**Watching it.** `GET /health` is the gateway's liveness; the compose health checks restart nothing by themselves, so add
your usual uptime monitor on `https://guard.example.com/health`. If SLMesh core stops, each workspace's `fail_mode`
decides (open = log and continue, closed = block); the dashboard's Overview shows "Checks without a guard".

**Logs.** `docker compose logs -f gateway worker`. Request bodies and API keys are not logged; the worker logs the
database address with the password hidden.

## 6. Security checklist before real traffic

- [ ] `.env` is `chmod 600`, backed up, not in git.
- [ ] Only ports 80/443 are reachable (`sudo ss -tlnp`, and the cloud firewall).
- [ ] `GUARD_API_KEY_ROLE=agent` (default in the prod overlay).
- [ ] Every person has their own account and the lowest role that works (viewer, reviewer, owner).
- [ ] `/admin/*` is only called from your own machine with `GUARD_ADMIN_TOKEN`; consider blocking it at Caddy (`respond /admin/* 403`).
- [ ] A restore from backup has been tested.
- [ ] The contract tests pass against the real core, and the red-team page scores are noted as your baseline.

## Sizing notes

**Core's CPUs decide throughput.** The image runs on CPU. It runs one model check per 2 CPUs at a time and answers 503 when
a check cannot start before its deadline; Guard then applies the workspace's fail mode. A proxied agent request makes about
three checks. Measured through the whole stack on one M1 Pro whose Docker VM shares 8 CPUs (see docs/E2E_RESULTS_2.md):

| `SLMESH_CPUS` | 100-character texts | 1,000-character texts at 5 requests/s |
|---|---|---|
| 2 (default) | 10 requests/s with nothing unavailable | 52% of checks unavailable |
| 6 | 25 requests/s with nothing unavailable | 18% unavailable |

Leave `SLMESH_THREADS` at 2: with 1 thread a long check takes longer than the 180 ms deadline. These numbers are low for
long text; measure on your own hardware, and expect to need dedicated CPUs.
The wrapper itself adds a few milliseconds (see `docs/PAPER_FACTS.md`, section 10.3).
Scale the gateway by adding replicas behind Caddy or a load balancer; they share Postgres and Redis (rate limits are shared).
The worker should run as exactly one instance.
