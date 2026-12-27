# Linux Server Fleet with Ansible

[![CI](https://github.com/aminesk12/IasS_Vagrant_ansible_Grafana/actions/workflows/ci.yml/badge.svg)](https://github.com/aminesk12/IasS_Vagrant_ansible_Grafana/actions/workflows/ci.yml)

Five bare Ubuntu servers become a monitored, firewalled, backed-up service with one command. Then the tests break it on purpose: a server is killed, a faulty release is deployed, and the database is erased and restored.

**Stack:** Ansible · Ubuntu · HAProxy · PostgreSQL · pgBackRest · Prometheus · Loki · Grafana · nftables · GitLab CI · GitHub Actions

```mermaid
flowchart LR
  U[Visitors] --> LB[lb<br/>HAProxy]
  LB --> W1[web1<br/>application]
  LB --> W2[web2<br/>application]
  W1 --> DB[(db<br/>PostgreSQL)]
  W2 --> DB
  DB -->|every change| O[ops<br/>backups, Prometheus,<br/>Loki, Grafana]
```

## What the tests prove

| Event | Result over several test runs |
|---|---|
| A web server is killed under traffic | No request lost |
| A new release, then a broken one | No request lost, the broken one is rolled back |
| The database's disk is erased | Service back in 9 to 13 s, the last 11 to 54 s of data lost |
| The deployment runs a second time | Nothing changes |

The data loss depends on when the failure happens. It is limited by design to about one minute, because PostgreSQL sends its changes to the backup server at least every 60 seconds. The database is small here: restoring a large one takes longer.

## Run it

You need Docker with about 4 GB of memory. The servers are containers that run systemd and SSH, so Ansible manages them as it would manage virtual machines.

```bash
docker compose up -d --build
docker compose run --rm control deploy
```

- Service: http://localhost:8085/events
- Grafana: http://localhost:3002
- Prometheus: http://localhost:9095/alerts

```bash
docker compose run --rm control test          # failures and security, about 2 minutes
docker compose run --rm control drill         # erases the database and restores it
docker compose run --rm control idempotence   # a second deployment changes nothing
```

`docker compose stop` keeps the servers. `docker compose down` deletes them, data included.

## Design decisions

**One server at a time.** Before touching a web server, Ansible asks HAProxy to stop sending it visitors and waits for current requests to end. It puts the server back only once the new release answers correctly. If it does not, the server returns to the previous release and the deployment stops, so the second server is never touched.

**A backup is only real once restored.** The `drill` command erases the database while a visitor keeps writing, restores it, then compares every accepted write with what came back. CI runs it on every change and every Monday.

**Backups live on another server.** The database and `ops` can only reach each other for that purpose, with a key restricted to one address.

**Closed by default.** Each server's firewall lists who may open which port. The load balancer cannot reach the database. SSH refuses passwords and root.

**No secret in Git.** Passwords are generated on the first deployment. Each server receives its own SSH identity and nobody else's.

**Alerts on silence.** An alert fires when no backup has *succeeded* for 3 hours, which also catches a backup job that no longer runs.

## Use it on real servers

Change the addresses in `inventory/hosts.yml` to Ubuntu 24.04 machines where the user `ops` has sudo and your SSH key, then run `ansible-playbook site.yml`. The roles do not know they are running in containers.

## Known limits

- Containers stand in for virtual machines and run privileged. This is a demonstration, not a way to host production.
- One load balancer, one database, one `ops` server: each is a single point of failure. The database is restored, not replicated.
- Alerts reach Alertmanager but are not sent to anyone: no email or chat is configured.
- No HTTPS, because the service is only reachable from your own machine.
- `.gitlab-ci.yml` runs the same commands as the GitHub workflow, but has not been run on GitLab yet.
