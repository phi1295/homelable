#!/usr/bin/env python3
"""List what runs on this machine, for Homelable. Reads only; changes nothing.

systemd starts this when Homelable opens its socket. It prints one JSON object
to that socket and exits. It never reads anything Homelable sends, so there is
nothing to tell it to do.

What it looks at:
  * systemd: which services exist, and whether they run
  * /proc: which ports are open, and which service opened each
  * Caddy's admin API on this machine: which web address leads to which port

What it deliberately leaves out: command lines, environment variables and the
rest of Caddy's configuration, because those can hold passwords.

Try it yourself:  sudo python3 -I host-services.py
"""

import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import urllib.request

FORMAT = 1
CADDY = "http://127.0.0.1:2019/config/apps/http/servers"
UNIT_DIRS = ("/etc/systemd/system", "/usr/local/lib/systemd/system")
PACKAGED = ("/lib/", "/usr/lib/", "/run/", "/dev/")
OWN = "homelable-host-services"
# Ports of the network itself, not something anyone would look up.
PLUMBING = {
    "avahi-daemon", "NetworkManager", "dhcpcd", "systemd-networkd", "systemd-timesyncd", "systemd-resolved",
    "chrony", "ntpsec", "ModemManager", "wpa_supplicant",
}
FIELDS = (
    "Id", "Description", "LoadState", "ActiveState", "Type", "FragmentPath", "WorkingDirectory", "TriggeredBy",
    "Listen", "Triggers",
)


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


# ── systemd ─────────────────────────────────────────────────────────────────


def show(*names):
    """`systemctl show` as {unit: {field: value}}. Listen repeats, so it is a list."""
    if not names:
        return {}
    try:
        out = subprocess.run(
            ["systemctl", "show", "--all", "--no-pager", "-p", ",".join(FIELDS), "--", *names],
            capture_output=True, text=True, timeout=15, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    units = {}
    for block in out.split("\n\n"):
        unit = {"Listen": []}
        for line in block.splitlines():
            key, _, value = line.partition("=")
            if key == "Listen":
                unit["Listen"].append(value)
            else:
                unit[key] = value
        if unit.get("Id"):
            units[unit["Id"]] = unit
    return units


def installed_here():
    """Services someone added to this machine, as opposed to the ones it shipped with."""
    names = []
    for folder in UNIT_DIRS:
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in entries:
            if not entry.name.endswith(".service") or "@" in entry.name or entry.name.startswith(OWN):
                continue
            if entry.is_symlink() and os.path.realpath(entry.path).startswith(PACKAGED):
                continue  # an alias, or a masked unit
            names.append(entry.name)
    return names


def state_of(unit):
    active = unit.get("ActiveState")
    if unit.get("LoadState") == "not-found":
        return "removed"
    if active == "failed":
        return "failed"
    if active in ("active", "activating", "reloading"):
        return "running"
    if ".timer" in unit.get("TriggeredBy", ""):
        return "scheduled"
    return "stopped"


# ── open ports ──────────────────────────────────────────────────────────────


def address(raw):
    """An address as /proc writes it: hex, each 32-bit word byte-swapped."""
    data = bytes.fromhex(raw)
    if sys.byteorder == "little":
        data = b"".join(data[i : i + 4][::-1] for i in range(0, len(data), 4))
    parsed = ipaddress.ip_address(data)
    return getattr(parsed, "ipv4_mapped", None) or parsed


def open_ports():
    """{socket inode: (protocol, port, only reachable from this machine)}."""
    found = {}
    for name, protocol, listening in (("tcp", "tcp", "0A"), ("tcp6", "tcp", "0A"), ("udp", "udp", "07"), ("udp6", "udp", "07")):
        for line in read(f"/proc/net/{name}").splitlines()[1:]:
            fields = line.split()
            if len(fields) < 10 or fields[3] != listening:
                continue
            host, port = fields[1].rsplit(":", 1)
            found[fields[9]] = (protocol, int(port, 16), address(host).is_loopback)
    return found


def owners(inodes):
    """{socket inode: process id}, the first process holding each."""
    found = {}
    for pid in sorted((int(p) for p in os.listdir("/proc") if p.isdigit())):
        try:
            handles = os.listdir(f"/proc/{pid}/fd")
        except OSError:
            continue
        for handle in handles:
            try:
                target = os.readlink(f"/proc/{pid}/fd/{handle}")
            except OSError:
                continue
            if target.startswith("socket:[") and target[8:-1] in inodes:
                found.setdefault(target[8:-1], pid)
    return found


def unit_of(pid):
    names = re.findall(r"/([^/\n]+\.service)", read(f"/proc/{pid}/cgroup"))
    return names[-1] if names else None


def program_of(pid):
    try:
        return os.path.basename(os.readlink(f"/proc/{pid}/exe")).removesuffix(" (deleted)")
    except OSError:
        return read(f"/proc/{pid}/comm").strip() or None


def ports_by_owner():
    """{(unit or None, program): {(protocol, port): local only}}."""
    ports = open_ports()
    held = owners(ports)
    waiting = {}  # systemd holds the port until someone connects
    for unit in show("*.socket").values():
        for listen in unit["Listen"]:
            match = re.search(r":(\d+) \((Stream|Datagram)\)", listen)
            service = (unit.get("Triggers") or "").split()
            if match and service:
                waiting[("tcp" if match[2] == "Stream" else "udp", int(match[1]))] = service[0]
    out = {}
    for inode, (protocol, port, local) in ports.items():
        pid = held.get(inode)
        if pid is None:
            continue
        unit = waiting.get((protocol, port)) if pid == 1 else unit_of(pid)
        program = None if pid == 1 else program_of(pid)
        if unit:
            unit = re.sub(r"@.*(?=\.service$)", "", unit)
        elif not program:
            continue
        mine = out.setdefault((unit, None if unit else program), {"ports": {}, "program": program})
        mine["program"] = mine["program"] or program
        key = (protocol, port)
        mine["ports"][key] = mine["ports"].get(key, True) and local
    return out


# ── Caddy ───────────────────────────────────────────────────────────────────


LABEL = re.compile(r"\{http\.request\.host\.labels\.(\d+)\}")


def caddy_servers():
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(CADDY, timeout=4) as reply:
            return json.load(reply) or {}
    except (OSError, ValueError):
        return {}


def caddy_sites(servers):
    """[{url, to}] — a web address and the host:port behind it, or None for plain files."""
    sites = []
    for server in (servers or {}).values():
        listen = [str(item).rsplit(":", 1)[-1] for item in server.get("listen") or []]
        port = listen[0] if listen else "443"
        automatic = server.get("automatic_https") or {}
        plain = (port == "80" or automatic.get("disable") is True) and not server.get("tls_connection_policies")
        suffix = "" if port in ("80", "443") else f":{port}"
        found = {}
        for route in server.get("routes") or []:
            walk(route, [], False, found)
        for host, backends in found.items():
            # A site with some paths sent elsewhere is still that site: prefer the whole-site backend.
            best = min(backends, key=lambda item: item[1]) if backends else (None, False)
            scheme = "http" if plain or host in (automatic.get("skip") or []) else "https"
            sites.append({"url": f"{scheme}://{host}{suffix}", "to": best[0]})
    return sites


def walk(route, hosts, partial, found):
    matches = route.get("match") or []
    named = [host for match in matches for host in match.get("host") or []]
    hosts = named or hosts
    partial = partial or any(set(match) - {"host"} for match in matches)
    for handler in route.get("handle") or []:
        kind = handler.get("handler")
        if kind == "subroute":
            for inner in handler.get("routes") or []:
                walk(inner, hosts, partial, found)
        elif kind in ("reverse_proxy", "file_server"):
            for host in hosts:
                if "*" in host or "{" in host:
                    continue
                backends = found.setdefault(host, [])
                if kind == "reverse_proxy":
                    dial = next((up.get("dial") for up in handler.get("upstreams") or [] if up.get("dial")), None)
                    looked_up = handler.get("dynamic_upstreams") or {}
                    if not dial and looked_up.get("name") and "{" not in looked_up["name"] + str(looked_up.get("port")):
                        dial = f"{looked_up['name']}:{looked_up.get('port') or 80}"
                    if dial and not dial.startswith("unix/"):
                        backends.append((dial, partial))


def caddy_patterns(servers):
    """Rules that turn any device's own name into a web address, such as <name>.home.example."""
    patterns = []
    for server in servers.values():
        routes, maps, named = [], [], set()
        gather(server.get("routes") or [], [], routes, maps, named)
        for hosts, upstream in routes:
            placeholder = LABEL.match(upstream.get("name") or "")
            wildcard = next((host for host in hosts if host.startswith("*.")), None)
            if not placeholder or not wildcard or int(placeholder[1]) != wildcard.count("."):
                continue
            port, ports = str(upstream.get("port") or "80"), {}
            for each in maps:
                if each.get("source") == placeholder[0] and port in (each.get("destinations") or []):
                    at = each["destinations"].index(port)
                    ports = {str(row.get("input")): str(row["outputs"][at]) for row in each.get("mappings") or []}
                    port = str((each.get("defaults") or ["80"])[at])
                    break
            suffix = wildcard[2:]
            patterns.append(
                {
                    "url": "https://{}." + suffix,
                    "to": upstream["name"].replace(placeholder[0], "{}"),
                    "port": port,
                    "ports": ports,
                    # Names with a rule of their own never reach this one.
                    "taken": sorted(h.removesuffix("." + suffix) for h in named if h.endswith("." + suffix) and "*" not in h),
                }
            )
    return patterns


def gather(routes, hosts, found, maps, named):
    for route in routes:
        own = [host for match in route.get("match") or [] for host in match.get("host") or []]
        named.update(own)
        for handler in route.get("handle") or []:
            if handler.get("handler") == "subroute":
                gather(handler.get("routes") or [], own or hosts, found, maps, named)
            elif handler.get("handler") == "map":
                maps.append(handler)
            elif handler.get("handler") == "reverse_proxy" and handler.get("dynamic_upstreams"):
                found.append((own or hosts, handler["dynamic_upstreams"]))


# ── the answer ──────────────────────────────────────────────────────────────


def machine():
    addresses, macs = [], []
    try:
        links = json.loads(
            subprocess.run(["ip", "-j", "addr"], capture_output=True, text=True, timeout=5, check=False).stdout or "[]"
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        links = []
    for link in links:
        # Only real network cards: a VPN or bridge address is not how the inventory knows this machine.
        if not os.path.exists(f"/sys/class/net/{link.get('ifname')}/device"):
            continue
        ips = [info["local"] for info in link.get("addr_info") or [] if info.get("family") == "inet"]
        if ips:
            addresses += ips
            macs.append(link.get("address"))
    return {"hostname": socket.gethostname(), "ips": addresses, "macs": macs}


def collect():
    owned = ports_by_owner()
    names = set(installed_here()) | {unit for unit, _ in owned if unit}
    units = show(*sorted(names))
    services = []
    for name in sorted(names):
        unit = units.get(name) or {}
        stem = name.removesuffix(".service")
        if stem in PLUMBING or stem.startswith(OWN) or name.startswith("user@"):
            continue
        mine = owned.get((name, None)) or {"ports": {}, "program": None}
        services.append(
            {
                "unit": name,
                "description": unit.get("Description") or None,
                "state": "running" if mine["ports"] else state_of(unit),
                "program": mine["program"],
                "folder": unit.get("WorkingDirectory") or None,
                "ports": listed(mine["ports"]),
            }
        )
    for (unit, program), mine in sorted(owned.items(), key=str):
        if unit is None and program not in PLUMBING:
            services.append(
                {"unit": None, "description": None, "state": "running", "program": program, "folder": None,
                 "ports": listed(mine["ports"])}
            )
    servers = caddy_servers()
    return {
        "format": FORMAT, "machine": machine(), "services": services,
        "sites": caddy_sites(servers), "patterns": caddy_patterns(servers),
    }


def listed(ports):
    # UDP next to TCP is discovery chatter; a service with only UDP is a real one (DNS, VPN).
    wanted = [key for key in ports if key[0] == "tcp"] or [key for key in ports if key[1] < 32768]
    return [{"port": port, "protocol": protocol, "local": ports[(protocol, port)]} for protocol, port in sorted(wanted, key=lambda k: k[1])]


if __name__ == "__main__":
    json.dump(collect(), sys.stdout)
    sys.stdout.flush()
