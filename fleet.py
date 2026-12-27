"""Commands for the fleet. Runs inside the control container:

    docker compose run --rm control deploy
"""
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

# "fleet.py" is the only entry point: CI runs exactly what a person runs
LB = "http://10.77.0.11"
OPS = "http://10.77.0.41"
SERVERS = {"lb": "10.77.0.11", "web1": "10.77.0.21", "web2": "10.77.0.22", "db": "10.77.0.31", "ops": "10.77.0.41"}

SSH = ["ssh", "-i", "/keys/id_ed25519", "-o", "BatchMode=yes", "-o", "UserKnownHostsFile=/keys/known_hosts",
       "-o", "StrictHostKeyChecking=yes"]


def http(url, data=None, timeout=5):
    """Return (status, headers, body). Status 0 means no answer at all."""
    request = urllib.request.Request(url, json.dumps(data).encode() if data else None,
                                     {"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()
    except OSError:
        return 0, {}, b""


def wait(what, condition, seconds=60):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise SystemExit(f"FAIL  timed out waiting for {what}")
        time.sleep(0.5)


def check(label, ok, detail=""):
    print(f"{'ok   ' if ok else 'FAIL '} {label}{': ' + str(detail) if detail != '' else ''}", flush=True)
    if not ok:
        raise SystemExit(1)


def playbook(*args, quiet=False):
    return subprocess.run(["ansible-playbook", *args], capture_output=quiet, text=True)


def on(host, command):
    """Run a shell command as root on one server."""
    return subprocess.run(["ansible", host, "-m", "ansible.builtin.shell", "-a", command], capture_output=True, text=True)


class Visitor(threading.Thread):
    """Someone who uses the service without stopping, and remembers every answer."""

    def __init__(self):
        super().__init__(daemon=True)
        self.running, self.results = True, []  # (time, message, accepted)

    def run(self):
        while self.running:
            message = f"visitor-{uuid.uuid4()}"
            status, _, _ = http(f"{LB}/events", {"message": message})
            self.results.append((time.time(), message, status == 201))
            time.sleep(0.1)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_):
        self.running = False
        self.join()

    @property
    def failures(self):
        return sum(not ok for _, _, ok in self.results)


def deploy(*args):
    for name, ip in SERVERS.items():
        wait(f"SSH on {name}", lambda ip=ip: subprocess.run(
            [*SSH, f"ops@{ip}", "true"], capture_output=True).returncode == 0)
    raise SystemExit(playbook("site.yml", *args).returncode)


def idempotence(*args):
    result = playbook("site.yml", *args, quiet=True)
    recap = result.stdout[result.stdout.rfind("PLAY RECAP"):]
    print(recap)
    if "changed=0" not in recap or any("changed=0" not in line for line in recap.splitlines() if "ok=" in line):
        print("\n".join(x for x in result.stdout.splitlines() if x.startswith(("TASK", "changed:"))))
    check("a second deployment changes nothing", result.returncode == 0 and all(
        "changed=0" in line and "failed=0" in line for line in recap.splitlines() if "ok=" in line))


def test():
    served = {http(LB)[1].get("X-Served-By") for _ in range(10)}
    check("both web servers answer", served == {"web1", "web2"}, sorted(served))
    check("metrics are not public", http(f"{LB}/metrics")[0] == 403)

    print("\nSecurity")
    probe = "timeout 3 bash -c 'echo > /dev/tcp/{}/{}'"
    check("the load balancer cannot reach the database", on("lb", probe.format(SERVERS["db"], 5432)).returncode != 0)
    check("a web server can", on("web1", probe.format(SERVERS["db"], 5432)).returncode == 0)
    root = subprocess.run([*SSH, f"root@{SERVERS['web1']}", "true"], capture_output=True)
    check("root cannot log in", root.returncode != 0)
    offered = subprocess.run([*SSH, "-o", "PreferredAuthentications=password", f"ops@{SERVERS['web1']}", "true"],
                             capture_output=True, text=True).stderr
    check("passwords are refused", "(publickey)" in offered)

    print("\nA web server dies")
    with Visitor() as visitor:
        time.sleep(2)
        on("web1", "systemctl kill --signal=SIGKILL app && systemctl stop app")
        time.sleep(8)
        only = {http(LB)[1].get("X-Served-By") for _ in range(6)}
        on("web1", "systemctl start app")
        time.sleep(4)
    check("the other one takes over", only == {"web2"})
    check("requests lost", visitor.failures <= 1, f"{visitor.failures} of {len(visitor.results)}")

    print("\nA new release, then a broken one")
    before = json.loads(http(LB)[2])["version"]
    with Visitor() as visitor:
        good = playbook("release.yml", "-e", "app_version=release-under-test", quiet=True)
        after = {json.loads(http(LB)[2])["version"] for _ in range(6)}
        broken = playbook("release.yml", "-e", "app_source=/fleet/tests/broken_app", "-e", "app_version=broken", quiet=True)
        still = {json.loads(http(LB)[2])["version"] for _ in range(6)}
        served = {http(LB)[1].get("X-Served-By") for _ in range(10)}
    check("the new release is everywhere", good.returncode == 0 and after == {"release-under-test"}, sorted(after))
    check("the broken release is refused", broken.returncode != 0 and "went back to release-under-test" in broken.stdout)
    check("visitors stay on the good one, on both servers", still == {"release-under-test"} and served == {"web1", "web2"})
    check("requests lost", visitor.failures == 0, f"{visitor.failures} of {len(visitor.results)}")
    check("back to the normal release", playbook("release.yml", quiet=True).returncode == 0
          and json.loads(http(LB)[2])["version"] == before)

    print("\nMonitoring")

    def targets():
        answer = json.loads(http(f"{OPS}:9090/api/v1/targets?state=active")[2] or b"{}")
        found = answer.get("data", {}).get("activeTargets", [])
        return [(t["labels"]["job"], t["labels"]["host"], t["health"]) for t in found]
    wait("every metric source", lambda: len(targets()) == 9 and all(t[2] == "up" for t in targets()), 90)
    check("metric sources up", True, len(targets()))
    age = json.loads(http(f"{OPS}:9090/api/v1/query?query=time()-fleet_backup_last_success_seconds")[2])["data"]["result"]
    check("the age of the last backup is known", len(age) == 1, f"{float(age[0]['value'][1]):.0f} s" if age else "missing")
    if http(f"{OPS}:3000/api/health")[0] == 200:
        def hosts():
            answer = json.loads(http(f"{OPS}:3000/api/datasources/proxy/uid/loki/loki/api/v1/label/host/values")[2] or b"{}")
            return set(answer.get("data") or [])
        try:
            wait("logs from every server", lambda: hosts() == set(SERVERS), 90)
        except SystemExit:
            print("received from:", hosts())
            print(http(f"{OPS}:3000/api/datasources/proxy/uid/loki/loki/api/v1/label/host/values")[::2])
            for unit in ("alloy", "loki", "grafana-server"):
                print(on("ops", f"journalctl -u {unit} -n 15 --no-pager -o cat | cut -c1-300").stdout)
            raise
        check("logs arrive from", True, ", ".join(sorted(hosts())))
    print("\nAll checks passed")


def drill():
    """Lose the whole database, restore it, and measure what it cost."""
    archived = 60
    with Visitor() as visitor:
        print(f"A visitor writes for {archived + 25} s...", flush=True)
        time.sleep(archived + 25)
        check("everything works before", visitor.failures == 0, f"{len(visitor.results)} events written")
        print("\nThe database server loses its disk", flush=True)
        lost_at = time.time()
        ok = playbook("disaster.yml", "-e", "i_know_this_deletes_the_database=true", quiet=True)
        check("database destroyed", ok.returncode == 0 and http(f"{LB}/events")[0] != 200)
        restored = playbook("restore.yml", quiet=True)
        if restored.returncode:
            print(restored.stdout[-3000:])
        check("restore finished", restored.returncode == 0)
        wait("the service", lambda: visitor.results[-1][2], 60)
        time.sleep(3)
    down = [t for t, _, ok in visitor.results if not ok]
    back_at = next(t for t, _, ok in visitor.results if ok and t > max(down))
    saved = {e["message"] for e in json.loads(http(f"{LB}/events?limit=100000", timeout=30)[2])}
    accepted = [(t, m) for t, m, ok in visitor.results if ok and t < min(down)]
    lost = [t for t, m in accepted if m not in saved]
    print("\nResult")
    check("service back after", back_at - lost_at < 180, f"{back_at - lost_at:.0f} s")
    window = min(down) - min(lost) if lost else 0
    check("data lost", window <= archived + 15, f"the last {window:.0f} s ({len(lost)} of {len(accepted)} events)")
    first_loss = min(lost, default=float("inf"))
    check("nothing older is missing", all(m in saved for t, m in accepted if t < first_loss))
    print("Drill passed")


COMMANDS = {"deploy": deploy, "idempotence": idempotence, "test": test, "drill": drill}
if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        raise SystemExit(f"Usage: docker compose run --rm control {'|'.join(COMMANDS)}")
    COMMANDS[sys.argv[1]](*sys.argv[2:])
