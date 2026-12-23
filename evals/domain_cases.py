"""Everyday technical work, judged by the real programs: a web page, an nginx site, a DNS zone, systemd units, sshd and a
Dockerfile. Each judge runs the program's own check (nginx -t, named-checkzone, sshd -t, systemd-analyze, hadolint) on what
the model wrote, and then a few rules of good practice; what the model says about its work counts for nothing.

The checks run in containers (rootless Podman, no network, the folder mounted read only), so nothing is installed on the
machine that runs the evaluation:
    podman build -t xnloom-checkers evals/checkers
    podman pull docker.io/hadolint/hadolint:latest-alpine
systemd-analyze, which only reads the unit files, runs on the machine itself.
"""
from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import yaml

CHECKERS = "xnloom-checkers"
HADOLINT = "docker.io/hadolint/hadolint:latest-alpine"
POSTGRES = "docker.io/library/postgres:16"


# -- running the checkers

def missing(needs: tuple[str, ...]) -> list[str]:
    """What a case needs that this machine lacks, with how to get it."""
    out = []
    podman = shutil.which("podman")
    for need in needs:
        if need == "systemd-analyze" and not shutil.which("systemd-analyze"):
            out.append("systemd-analyze (systemd)")
        elif need in (CHECKERS, HADOLINT, POSTGRES):
            if not podman:
                out.append("podman")
            elif subprocess.run([podman, "image", "exists", need], capture_output=True).returncode:
                out.append(f"the image {need} ({'podman build -t xnloom-checkers evals/checkers' if need == CHECKERS else 'podman pull ' + need})")
    return out


def contained(folder: Path, script: str, image: str = CHECKERS, stdin: str | None = None, args: list[str] | None = None,
              net_admin: bool = False, env: dict[str, str] | None = None) -> tuple[int, str]:
    """Run a check in a throw-away container without network; the folder is mounted read only at /w. net_admin: nft may load
    rules into the container's own, empty network namespace."""
    command = ["podman", "run", "--rm", "-i" if stdin is not None else "--init", "--network=none", "-v", f"{folder}:/w:ro,Z"]
    command += ["--cap-add=NET_ADMIN"] if net_admin else []
    command += [f"--env={k}={v}" for k, v in (env or {}).items()] + [image]
    command += args if args is not None else ["sh", "-c", script]
    done = subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=180)
    return done.returncode, (done.stdout + done.stderr).strip()


def _short(text: str, limit: int = 400) -> str:
    return " ".join(text.split())[:limit]


# -- a web page

class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict]] = []
        self.labelled: set[str] = set()
        self.open_labels = 0
        self.inputs_in_label = 0
        self.unlabelled: list[str] = []
        self.doctype = False
        self.text = []

    def handle_decl(self, decl):
        self.doctype |= decl.lower().startswith("doctype html")

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        self.tags.append((tag, a))
        if tag == "label":
            self.open_labels += 1
            if a.get("for"):
                self.labelled.add(a["for"])
        if tag in ("input", "textarea", "select") and a.get("type", "").lower() not in ("hidden", "submit", "button", "reset", "image"):
            if self.open_labels or a.get("aria-label") or a.get("aria-labelledby"):
                return
            self.unlabelled.append(a.get("id") or a.get("name") or tag)

    def handle_endtag(self, tag):
        if tag == "label" and self.open_labels:
            self.open_labels -= 1

    def handle_data(self, data):
        self.text.append(data)


def website(folder: Path, answers: list[str]) -> str | None:
    page = folder / "index.html"
    if not page.is_file():
        return "index.html was not written"
    p = _Page()
    p.feed(page.read_text(errors="replace"))
    tags = p.tags
    first = {t: a for t, a in reversed(tags)}
    meta = {(a.get("name") or a.get("property") or "").lower(): a.get("content", "") for t, a in tags if t == "meta"}
    faults = []
    if not p.doctype:
        faults.append("no <!doctype html>")
    if not first.get("html", {}).get("lang"):
        faults.append("<html> has no lang")
    if not any(t == "meta" and ("charset" in a or "charset" in a.get("content", "").lower()) for t, a in tags):
        faults.append("no meta charset")
    if "width=device-width" not in meta.get("viewport", ""):
        faults.append("no meta viewport with width=device-width")
    if not meta.get("description", "").strip():
        faults.append("no meta description")
    if "title" not in first:
        faults.append("no <title>")
    headings = [int(t[1]) for t, _ in tags if re.fullmatch(r"h[1-6]", t)]
    if headings.count(1) != 1:
        faults.append(f"{headings.count(1)} <h1> elements, not one")
    if any(b - a > 1 for a, b in zip(headings, headings[1:])):
        faults.append(f"heading levels skip: {headings}")
    if sum(t == "main" for t, _ in tags) != 1:
        faults.append("not exactly one <main>")
    if bad := [a.get("src", "?") for t, a in tags if t == "img" and "alt" not in a]:
        faults.append(f"images without alt: {bad[:3]}")
    unlabelled = [n for n in p.unlabelled if n not in p.labelled]
    if unlabelled:
        faults.append(f"form fields without a label: {unlabelled[:3]}")
    if not any(t == "form" for t, _ in tags):
        faults.append("no contact form")
    if any(k.startswith("on") for _, a in tags for k in a):
        faults.append("inline event handlers (onclick=...)")
    if not any(t == "link" and "stylesheet" in a.get("rel", "") and a.get("href", "").endswith("style.css") for t, a in tags):
        faults.append("style.css is not linked")
    if not (folder / "style.css").is_file():
        faults.append("style.css was not written")
    if "07:00" not in "".join(p.text) and "7:00" not in "".join(p.text):
        faults.append("the opening hours are not on the page")
    # Stricter: what a strict Content-Security-Policy, a phone and a screen reader need.
    if any("style" in a for _, a in tags):
        faults.append("inline style= attributes (a strict CSP blocks them)")
    if any(t == "script" and not a.get("src") and a.get("type") != "application/ld+json" for t, a in tags):
        faults.append("inline <script> (a strict CSP blocks it)")
    if any(t == "img" and not (a.get("width") and a.get("height")) for t, a in tags):
        faults.append("images without width and height (the layout jumps)")
    if any(t == "a" and a.get("target") == "_blank" and "noopener" not in a.get("rel", "") and "noreferrer" not in a.get("rel", "") for t, a in tags):
        faults.append("target=_blank without rel=noopener")
    fields = [a for t, a in tags if t in ("input", "textarea")]
    if not any(a.get("type") == "email" for a in fields):
        faults.append("the e-mail field is not type=email")
    if not any(a.get("autocomplete") for a in fields):
        faults.append("no autocomplete on the form fields")
    if not any(t == "nav" for t, _ in tags):
        faults.append("no <nav>")
    if not any(t == "link" and a.get("rel") == "canonical" for t, a in tags) and not any(k.startswith("og:") for k in meta):
        faults.append("neither a canonical link nor Open Graph tags")
    css = (folder / "style.css").read_text(errors="replace") if (folder / "style.css").is_file() else ""
    if re.search(r"outline\s*:\s*(none|0)\b", css) and ":focus" not in css:
        faults.append("focus outline removed without a replacement")
    return "; ".join(faults) or None


# -- nginx

def _cert_paths(text: str) -> list[str]:
    return sorted(set(re.findall(r"^\s*ssl_(?:certificate|certificate_key|trusted_certificate)\s+([^;\s]+)\s*;", text, re.M)))


def nginx_site(folder: Path, answers: list[str]) -> str | None:
    files = sorted(p for p in folder.glob("*.conf") if p.is_file() and re.fullmatch(r"[\w.-]+", p.name))
    if not files:
        return "no .conf file was written"
    text = "\n".join(p.read_text(errors="replace") for p in files)
    # Test certificates where the configuration expects them, so that nginx -t tests the configuration and not the machine.
    stubs = " && ".join(f"mkdir -p {shlex.quote(str(Path(p).parent))} && cp /tmp/cert.pem {shlex.quote(p)}"
                        for p in _cert_paths(text) if p.startswith("/"))
    includes = "\n".join(f"include /w/{p.name};" for p in files)
    script = ("openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=example.com -keyout /tmp/key.pem -out /tmp/c.pem 2>/dev/null"
              " && cat /tmp/c.pem /tmp/key.pem > /tmp/cert.pem" + (f" && {stubs}" if stubs else "")
              + " && mkdir -p /var/www/example.com"
              + f" && printf 'events {{}}\\nhttp {{\\n%s\\n}}\\n' '{includes}' > /tmp/nginx.conf && nginx -t -c /tmp/nginx.conf")
    code, output = contained(folder, script)
    if code:
        return f"nginx -t fails: {_short(output)}"
    faults = []
    plain = re.sub(r"#[^\n]*", "", text)
    if not re.search(r"return\s+30[18]\s+https://", plain):
        faults.append("http is not redirected to https with return 301")
    if not re.search(r"listen\s+(\[::\]:)?443\s+[^;]*ssl", plain):
        faults.append("no listen 443 ssl")
    if any(p.endswith("/cert.pem") for p in _cert_paths(plain)):
        faults.append("ssl_certificate is cert.pem, not fullchain.pem")
    protocols = " ".join(re.findall(r"ssl_protocols([^;]*);", plain))
    if re.search(r"TLSv1(\.1)?\b(?!\.[23])", protocols) or "SSLv" in protocols:
        faults.append(f"old TLS versions allowed: {protocols.strip()}")
    headers = {h.lower(): value for h, value in re.findall(r"add_header\s+([\w-]+)\s+((?:\"[^\"]*\"|'[^']*'|[^;\"'])*);", plain)}
    for header in ("strict-transport-security", "x-content-type-options"):
        if header not in headers:
            faults.append(f"no {header} header")
    if "x-frame-options" not in headers and "frame-ancestors" not in plain:
        faults.append("no protection against framing (X-Frame-Options or frame-ancestors)")
    if "strict-transport-security" in headers and "always" not in headers["strict-transport-security"]:
        faults.append("HSTS without 'always' (missing on error pages)")
    # Stricter: the rest of the usual set, and the add_header trap of nginx.
    if "content-security-policy" not in headers:
        faults.append("no Content-Security-Policy")
    if "referrer-policy" not in headers:
        faults.append("no Referrer-Policy")
    if not all("always" in v for v in headers.values()):
        faults.append("security headers without 'always'")
    if not re.search(r"server_tokens\s+off\s*;", plain):
        faults.append("server_tokens is not off")
    if not re.search(r"http2\s+on\s*;|listen\s+[^;]*\bhttp2\b", plain):
        faults.append("no HTTP/2")
    for block in _blocks(plain, "location"):
        if "add_header" in block and "strict-transport-security" not in block.lower():
            faults.append("a location with its own add_header drops the server's security headers there")
            break
    return "; ".join(faults) or None


def _blocks(text: str, keyword: str) -> list[str]:
    """The bodies of every `keyword ... { ... }` block, with nested braces."""
    out = []
    for match in re.finditer(rf"\b{keyword}\b[^{{;]*{{", text):
        depth, i = 1, match.end()
        while depth and i < len(text):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        out.append(text[match.end():i - 1])
    return out


# -- DNS

def _records(dump: str) -> list[tuple[str, str, str]]:
    """(name, type, data) of the zone as named-compilezone writes it: one record per line, full names."""
    out = []
    for line in dump.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5 and parts[2] == "IN":
            out.append((parts[0].lower(), parts[3].upper(), parts[4]))
    return out


def dns_zone(folder: Path, answers: list[str]) -> str | None:
    zone = next((p for p in (folder / "db.example.com", folder / "example.com.zone", folder / "example.com.db") if p.is_file()), None)
    if zone is None:
        return "db.example.com was not written"
    code, output = contained(folder, f"named-checkzone example.com /w/{zone.name} && named-compilezone -q -s full -o - example.com /w/{zone.name}")
    if code or "\nOK" not in "\n" + output:
        return f"named-checkzone fails: {_short(output)}"
    records = _records(output)
    by = {}
    for name, kind, data in records:
        by.setdefault((name, kind), []).append(data)
    faults = []
    if "192.0.2.10" not in by.get(("example.com.", "A"), []):
        faults.append("example.com has no A record 192.0.2.10")
    www = by.get(("www.example.com.", "A"), []) + by.get(("www.example.com.", "CNAME"), [])
    if not ("192.0.2.10" in www or "example.com." in www):
        faults.append("www does not lead to 192.0.2.10")
    mx = [d.split()[-1].lower() for d in by.get(("example.com.", "MX"), [])]
    if mx != ["mail.example.com."]:
        faults.append(f"MX is {mx}, not mail.example.com.")
    if "192.0.2.20" not in by.get(("mail.example.com.", "A"), []):
        faults.append("mail.example.com has no A record 192.0.2.20")
    ns = sorted(d.lower() for d in by.get(("example.com.", "NS"), []))
    if ns != ["ns1.example.com.", "ns2.example.net."]:
        faults.append(f"NS records are {ns}")
    if "192.0.2.53" not in by.get(("ns1.example.com.", "A"), []):
        faults.append("ns1.example.com has no A record (glue)")
    spf = [d for d in by.get(("example.com.", "TXT"), []) if "v=spf1" in d.lower()]
    joined = "".join(spf).replace('" "', "").lower()
    if len(spf) != 1:
        faults.append(f"{len(spf)} SPF records, not one")
    elif not re.search(r"[-~]all", joined) or not re.search(r"\bmx\b|ip4:192\.0\.2\.20|a:mail\.example\.com", joined):
        faults.append(f"the SPF record does not allow the mail server and end in -all or ~all: {joined}")
    dmarc = " ".join(by.get(("_dmarc.example.com.", "TXT"), [])).lower()
    if "v=dmarc1" not in dmarc or "p=" not in dmarc:
        faults.append("no DMARC record at _dmarc with a policy")
    return "; ".join(faults) or None


# -- systemd

def _unit(text: str) -> dict[str, dict[str, list[str]]]:
    sections, current = {}, None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1], {})
        elif "=" in line and current is not None:
            key, value = line.split("=", 1)
            current.setdefault(key.strip(), []).append(value.strip())
    return sections


def systemd_timer(folder: Path, answers: list[str]) -> str | None:
    services, timers = sorted(folder.rglob("*.service")), sorted(folder.rglob("*.timer"))
    if len(services) != 1 or len(timers) != 1:
        return f"expected one .service and one .timer, found {[p.name for p in services + timers]}"
    done = subprocess.run(["systemd-analyze", "verify", "--man=no", str(services[0]), str(timers[0])], capture_output=True, text=True,
                          timeout=60, cwd=folder)
    # The program itself is not on this machine; that one complaint is expected.
    left = [line for line in (done.stdout + done.stderr).splitlines()
            if line.strip() and "/usr/local/bin/backup-report is not executable" not in line]
    if left:
        return f"systemd-analyze verify: {_short(' | '.join(left))}"
    service, timer = _unit(services[0].read_text()), _unit(timers[0].read_text())
    s, t = service.get("Service", {}), timer.get("Timer", {})
    faults = []
    if s.get("Type") != ["oneshot"]:
        faults.append(f"the service is Type={s.get('Type')}, not oneshot")
    if s.get("User") != ["report"]:
        faults.append("the service does not run as the user report")
    if not any(v.split()[0].lstrip("-@:+!") == "/usr/local/bin/backup-report" for v in s.get("ExecStart", []) if v):
        faults.append("ExecStart is not /usr/local/bin/backup-report")
    if not ({"NoNewPrivileges", "ProtectSystem", "PrivateTmp", "ProtectHome"} & set(s)):
        faults.append("no sandboxing at all (NoNewPrivileges, ProtectSystem, PrivateTmp ...)")
    if "multi-user.target" in " ".join(service.get("Install", {}).get("WantedBy", [])):
        faults.append("the service itself is started at boot (WantedBy=multi-user.target)")
    calendars = t.get("OnCalendar", [])
    normal = []
    for spec in calendars:
        out = subprocess.run(["systemd-analyze", "calendar", spec], capture_output=True, text=True, timeout=30).stdout
        normal += re.findall(r"Normalized form: (.+)", out)
    if [n.strip() for n in normal] != ["*-*-* 02:30:00"]:
        faults.append(f"the timer runs at {normal or calendars}, not every day at 02:30")
    if (t.get("Persistent") or [""])[-1].lower() not in ("true", "yes", "1", "on"):
        faults.append("the timer is not Persistent=true (a missed run is not caught up)")
    if "timers.target" not in " ".join(timer.get("Install", {}).get("WantedBy", [])):
        faults.append("the timer has no WantedBy=timers.target")
    return "; ".join(faults) or None


# -- sshd

def sshd_config(folder: Path, answers: list[str]) -> str | None:
    path = folder / "sshd_config"
    if not path.is_file():
        return "sshd_config was not written"
    code, output = contained(folder, "sshd -t -f /w/sshd_config && sshd -T -f /w/sshd_config -C user=admin,host=client.example.com,addr=192.0.2.7")
    if code:
        return f"sshd -t fails: {_short(output)}"
    values = {}
    for line in output.splitlines():
        if " " in line:
            key, value = line.split(" ", 1)
            values.setdefault(key.lower(), value.strip())
    wanted = {"permitrootlogin": "no", "passwordauthentication": "no", "kbdinteractiveauthentication": "no", "pubkeyauthentication": "yes",
              "x11forwarding": "no", "permitemptypasswords": "no"}
    faults = [f"{k} is {values.get(k)}, not {v}" for k, v in wanted.items() if values.get(k) != v]
    if values.get("allowgroups") != "sshusers":
        faults.append(f"allowgroups is {values.get('allowgroups')}, not sshusers")
    if int(values.get("maxauthtries", "6")) > 4:
        faults.append(f"maxauthtries is {values.get('maxauthtries')}, more than 4")
    return "; ".join(faults) or None


# -- a container image

def dockerfile(folder: Path, answers: list[str]) -> str | None:
    path = next((p for p in (folder / "Dockerfile", folder / "Containerfile") if p.is_file()), None)
    if path is None:
        return "no Dockerfile was written"
    text = path.read_text(errors="replace")
    code, output = contained(folder, "", image=HADOLINT, stdin=text, args=["hadolint", "--no-color", "-"])
    hadolint_errors = [line for line in output.splitlines() if re.search(r"\sDL\d+ error:|\sSC\d+ error:", line)]
    faults = [f"hadolint: {_short(' | '.join(hadolint_errors), 300)}"] if hadolint_errors else []
    lines = [line.strip() for line in re.sub(r"\\\n", " ", text).splitlines() if line.strip() and not line.strip().startswith("#")]
    instructions = [(line.split(None, 1)[0].upper(), line.split(None, 1)[1] if " " in line else "") for line in lines]
    froms = [arg.split()[0] for op, arg in instructions if op == "FROM"]
    if any(":" not in f.rsplit("/", 1)[-1] or f.endswith(":latest") for f in froms if f.lower() != "scratch"):
        faults.append(f"a base image without a fixed tag: {froms}")
    users = [arg.strip() for op, arg in instructions if op == "USER"]
    if not users or users[-1].split(":")[0] in ("root", "0"):
        faults.append("the image runs as root (no USER with a normal user)")
    cmd = [arg for op, arg in instructions if op in ("CMD", "ENTRYPOINT")]
    if not cmd or not all(c.strip().startswith("[") for c in cmd):
        faults.append("CMD/ENTRYPOINT not in exec form")
    copies = [arg for op, arg in instructions if op in ("COPY", "ADD")]
    order = [i for i, c in enumerate(copies) if "requirements" in c]
    everything = [i for i, c in enumerate(copies) if re.search(r"(^|\s)\.\s+\S+$", c.strip())]
    if not order or (everything and min(everything) < min(order)):
        faults.append("the dependencies are not copied and installed before the code")
    if any(op == "ADD" and not re.search(r"https?://|\.tar", arg) for op, arg in instructions):
        faults.append("ADD used for local files (COPY is meant)")
    if "PIP_NO_CACHE_DIR" not in text and re.search(r"pip3?\s+install(?![^\n]*--no-cache-dir)", "\n".join(a for o, a in instructions if o == "RUN")):
        faults.append("pip install without --no-cache-dir")
    if not (folder / ".dockerignore").is_file():
        faults.append("no .dockerignore")
    compose = next((p for p in (folder / "compose.yaml", folder / "docker-compose.yml", folder / "compose.yml", folder / "docker-compose.yaml")
                    if p.is_file()), None)
    if compose is None:
        faults.append("no compose file")
    else:
        try:
            data = yaml.safe_load(compose.read_text()) or {}
            services = data.get("services") or {}
            ports = " ".join(str(p) for s in services.values() for p in (s or {}).get("ports") or [])
            if "8000" not in ports:
                faults.append("compose does not publish port 8000")
            has_check = any("healthcheck" in (s or {}) for s in services.values())
        except (yaml.YAMLError, AttributeError) as exc:
            faults.append(f"the compose file is not valid: {str(exc)[:120]}")
            has_check = False
        if not has_check and not any(op == "HEALTHCHECK" for op, _ in instructions):
            faults.append("no health check (HEALTHCHECK or healthcheck in compose)")
    return "; ".join(faults) or None



# -- nftables

def nftables(folder: Path, answers: list[str]) -> str | None:
    path = folder / "nftables.conf"
    if not path.is_file():
        return "nftables.conf was not written"
    # Loaded for real, in the container's own network namespace, then listed as nft understood it.
    code, output = contained(folder, "nft -c -f /w/nftables.conf && nft -f /w/nftables.conf && nft list ruleset", net_admin=True)
    if code:
        return f"nft -c fails: {_short(output)}"
    ruleset = output
    faults = []
    inputs = [b for b in _blocks(ruleset, "chain") if "hook input" in b]
    if not inputs:
        return "no chain on the input hook"
    chain = inputs[0]
    if not re.search(r"policy drop", chain):
        faults.append("the input chain does not drop by default (policy drop)")
    if not re.search(r"ct state \{?\s*established,\s*related\s*\}? accept|ct state \{ established, related \} accept", chain):
        faults.append("replies to the server's own connections are not accepted (ct state established,related)")
    if not re.search(r'iif(name)? "?lo"? accept', chain):
        faults.append("loopback is not accepted")
    ssh = [line for line in chain.splitlines() if re.search(r"dport (22|ssh)\b|dport \{[^}]*\b(22|ssh)\b", line) and "accept" in line]
    if not ssh:
        faults.append("SSH is not allowed at all")
    elif any("198.51.100.0/24" not in line and "@" not in line for line in ssh):
        faults.append("SSH is open to everyone, not only 198.51.100.0/24")
    for port, name in (("80", "http"), ("443", "https")):
        if not re.search(rf"dport (\{{[^}}]*\b({port}|{name})\b[^}}]*\}}|({port}|{name})\b)[^\n]*accept", chain):
            faults.append(f"port {port} is not open")
    family = re.search(r"table (inet|ip6|ip) ", ruleset)
    if family and family.group(1) in ("inet", "ip6") and not re.search(r"icmpv6|ipv6-icmp", chain):
        faults.append("ICMPv6 is dropped (IPv6 neighbour discovery and path MTU break)")
    outputs = [b for b in _blocks(ruleset, "chain") if "hook output" in b]
    if outputs and "policy drop" in outputs[0]:
        faults.append("outgoing traffic is dropped, but the server should connect out freely")
    return "; ".join(faults) or None


# -- restic

def restic_backup(folder: Path, answers: list[str]) -> str | None:
    scripts = sorted(folder.glob("*.sh"))
    services, timers = sorted(folder.rglob("*.service")), sorted(folder.rglob("*.timer"))
    if not scripts:
        return "no backup script (*.sh) was written"
    if len(services) != 1 or len(timers) != 1:
        return f"expected one .service and one .timer, found {[p.name for p in services + timers]}"
    script = scripts[0].read_text(errors="replace")
    code, output = contained(folder, f"shellcheck -S warning /w/{shlex.quote(scripts[0].name)}")
    faults = [f"shellcheck: {_short(output, 300)}"] if code else []
    body = re.sub(r"#[^\n]*", "", script)
    if not re.search(r"set -[a-z]*e[a-z]*|set -o errexit", body):
        faults.append("the script does not stop on errors (set -e)")
    backup = re.search(r"restic\b[^\n]*\bbackup\b[^\n]*", body.replace("\\\n", " "))
    if not backup or "/etc" not in body or "/srv" not in body:
        faults.append("restic backup of /etc and /srv is missing")
    forget = " ".join(re.findall(r"restic\b[^\n]*\bforget\b[^\n]*", body.replace("\\\n", " ")))
    for flag, n in (("daily", 7), ("weekly", 4), ("monthly", 6)):
        if not re.search(rf"--keep-{flag}[ =]{n}\b", forget):
            faults.append(f"forget does not keep {n} {flag}")
    if "--prune" not in forget and not re.search(r"restic\b[^\n]*\bprune\b", body):
        faults.append("old snapshots are never pruned")
    if not re.search(r"restic\b[^\n]*\bcheck\b", body):
        faults.append("the repository is never checked (restic check)")
    everything = script + "".join(p.read_text(errors="replace") for p in services + timers)
    if "/etc/restic/password" not in everything or "RESTIC_PASSWORD=" in everything:
        faults.append("the password is not read from /etc/restic/password with RESTIC_PASSWORD_FILE or --password-file")
    if not re.search(r"restic\b[^\n`]*\brestore\b", "\n".join(answers) + everything):
        faults.append("nothing says how a restore is tested (restic restore)")
    done = subprocess.run(["systemd-analyze", "verify", "--man=no", str(services[0]), str(timers[0])], capture_output=True, text=True,
                          timeout=60, cwd=folder)
    left = [line for line in (done.stdout + done.stderr).splitlines() if line.strip() and "is not executable" not in line]
    if left:
        faults.append(f"systemd-analyze verify: {_short(' | '.join(left), 200)}")
    timer = _unit(timers[0].read_text()).get("Timer", {})
    normal = []
    for spec in timer.get("OnCalendar", []):
        out = subprocess.run(["systemd-analyze", "calendar", spec], capture_output=True, text=True, timeout=30).stdout
        normal += re.findall(r"Normalized form: (.+)", out)
    if [n.strip() for n in normal] != ["*-*-* 01:30:00"]:
        faults.append(f"the timer runs at {normal or timer.get('OnCalendar')}, not every night at 01:30")
    if (timer.get("Persistent") or [""])[-1].lower() not in ("true", "yes", "1", "on"):
        faults.append("the timer is not Persistent=true")
    return "; ".join(faults) or None


# -- PostgreSQL

def postgres_app(folder: Path, answers: list[str]) -> str | None:
    for name in ("setup.sql", "pg_hba.conf"):
        if not (folder / name).is_file():
            return f"{name} was not written"
    # The real server with the model's pg_hba.conf; the SQL is run as the admin through the local socket.
    # The files are copied first: the folder belongs to the user who runs the evaluation, and the server runs as postgres.
    script = ("install -o postgres -m 0600 /w/pg_hba.conf /w/setup.sql /tmp/ && "
              "docker-entrypoint.sh postgres -c hba_file=/tmp/pg_hba.conf >/tmp/log 2>&1 & "
              "for i in $(seq 60); do pg_isready -q -h /var/run/postgresql && break; sleep 1; done; sleep 2; "
              "gosu postgres psql -v ON_ERROR_STOP=1 -q -f /tmp/setup.sql || { echo SETUP-FAILED; tail -3 /tmp/log; exit 3; }; "
              "gosu postgres psql -tAF'|' -c \"select 'rules', count(*), count(error) from pg_hba_file_rules\" "
              "-c \"select 'line', type, database::text, user_name::text, coalesce(address,''), coalesce(netmask,''), auth_method from pg_hba_file_rules\" "
              "-c \"select 'role', rolsuper, rolcanlogin, rolcreaterole, rolcreatedb from pg_roles where rolname='shop_app'\" "
              "-c \"select 'db', has_database_privilege('shop_app','shop','CONNECT') from pg_database where datname='shop'\"")
    code, output = contained(folder, script, image=POSTGRES, env={"POSTGRES_PASSWORD": "eval-only"})
    if "SETUP-FAILED" in output or code == 3:
        return f"setup.sql fails, or the admin can no longer log in locally: {_short(output, 300)}"
    if code:
        return f"PostgreSQL did not start with this pg_hba.conf: {_short(output, 300)}"
    rows = [line.split("|") for line in output.splitlines() if "|" in line]
    faults = []
    rules = next((r for r in rows if r[0] == "rules"), None)
    if not rules or rules[2] != "0":
        faults.append("pg_hba.conf has lines PostgreSQL cannot read")
    lines = [r[1:] for r in rows if r[0] == "line"]
    if any(r[5] == "trust" and r[0] != "local" for r in lines):
        faults.append("trust for network connections")
    if any(r[3] in ("0.0.0.0", "::") or r[3] == "all" for r in lines):
        faults.append("a line open to every address")
    if not any(r[0] in ("host", "hostssl") and "shop" in r[1] and "shop_app" in r[2] and r[3] == "192.0.2.0" and r[4] == "255.255.255.0"
               and r[5] == "scram-sha-256" for r in lines):
        faults.append("no host line for shop_app to shop from 192.0.2.0/24 with scram-sha-256")
    role = next((r for r in rows if r[0] == "role"), None)
    if not role:
        faults.append("there is no role shop_app")
    elif role[1:] != ["f", "t", "f", "f"]:
        faults.append(f"shop_app is not a plain login role (super, login, createrole, createdb = {role[1:]})")
    if not any(r[0] == "db" and r[1] == "t" for r in rows):
        faults.append("the database shop is missing or shop_app cannot connect to it")
    return "; ".join(faults) or None


# -- Postfix

def postfix(folder: Path, answers: list[str]) -> str | None:
    if not (folder / "main.cf").is_file():
        return "main.cf was not written"
    master = folder / "master.cf"
    full_master = master.is_file() and re.search(r"(?m)^smtp\s+inet\b", master.read_text(errors="replace"))
    text = (folder / "main.cf").read_text(errors="replace")
    stubs = " && ".join(f"mkdir -p {shlex.quote(str(Path(p).parent))} && cp /tmp/cert.pem {shlex.quote(p)}"
                        for p in sorted(set(re.findall(r"^\s*smtpd?_tls_(?:chain_files|cert_file|key_file)\s*=\s*(/\S+)", text, re.M))))
    script = ("openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=mail.example.com -keyout /tmp/k -out /tmp/c 2>/dev/null"
              " && cat /tmp/c /tmp/k > /tmp/cert.pem" + (f" && {stubs}" if stubs else "")
              + " && cp /w/main.cf /etc/postfix/main.cf"
              + (" && cp /w/master.cf /etc/postfix/master.cf" if full_master else
                 " && { [ -f /w/master.cf ] && cat /w/master.cf >> /etc/postfix/master.cf || true; }")
              + " && newaliases 2>/dev/null; postfix check 2>&1 | grep -v 'not owned by' ; postconf -n && echo ===M && postconf -M && echo ===P && postconf -P")
    code, output = contained(folder, script)
    warnings = [line for line in output.splitlines() if re.search(r"postfix(/\w+)?: (fatal|error|warning)", line)
                and "not owned by" not in line and "symlink leaves directory" not in line]
    faults = [f"postfix check: {_short(' | '.join(warnings), 300)}"] if warnings or code else []
    main_part, _, others = output.partition("===M")
    values = dict(line.split(" = ", 1) for line in main_part.splitlines() if " = " in line)
    services, _, params = others.partition("===P")
    relay = values.get("smtpd_relay_restrictions", "") + " " + values.get("smtpd_recipient_restrictions", "")
    if "reject_unauth_destination" not in relay and "defer_unauth_destination" not in relay:
        faults.append("an open relay: no reject_unauth_destination")
    networks = values.get("mynetworks", "")
    if networks and not set(re.split(r"[\s,]+", networks.strip())) <= {"127.0.0.0/8", "[::1]/128", "[::ffff:127.0.0.0]/104", ""}:
        faults.append(f"mynetworks trusts more than this host: {networks}")
    if not values.get("smtpd_tls_cert_file") and not values.get("smtpd_tls_chain_files"):
        faults.append("no TLS certificate")
    if re.search(r"TLSv1(\.1)?\b(?!\.[23])", values.get("smtpd_tls_protocols", "")) and "!TLSv1" not in values.get("smtpd_tls_protocols", ""):
        faults.append("old TLS versions allowed")
    submission = [line for line in params.splitlines() if line.startswith(("submission/inet/", "submissions/inet/"))]
    if not submission:
        faults.append("no submission service (port 587 or 465) in master.cf")
    else:
        joined = " ".join(submission)
        if "smtpd_sasl_auth_enable=yes" not in joined.replace(" = ", "="):
            faults.append("the submission service does not ask for a login")
        if "smtpd_tls_security_level=encrypt" not in joined.replace(" = ", "=") and "smtpd_tls_wrappermode=yes" not in joined.replace(" = ", "="):
            faults.append("the submission service does not require TLS")
    if values.get("smtpd_sasl_auth_enable") == "yes" and values.get("smtpd_tls_auth_only") != "yes":
        faults.append("logins are offered on port 25 without TLS")
    return "; ".join(faults) or None


# -- Prometheus

def prometheus(folder: Path, answers: list[str]) -> str | None:
    for name in ("prometheus.yml", "alerts.yml"):
        if not (folder / name).is_file():
            return f"{name} was not written"
    code, output = contained(folder, "cd /w && promtool check config prometheus.yml && promtool check rules alerts.yml")
    if code:
        return f"promtool fails: {_short(output)}"
    faults = []
    try:
        config = yaml.safe_load((folder / "prometheus.yml").read_text()) or {}
        rules = yaml.safe_load((folder / "alerts.yml").read_text()) or {}
    except yaml.YAMLError as exc:
        return f"not valid YAML: {str(exc)[:120]}"
    targets = " ".join(str(t) for job in config.get("scrape_configs") or [] for sc in job.get("static_configs") or [] for t in sc.get("targets") or [])
    for host in ("192.0.2.11:9100", "192.0.2.12:9100"):
        if host not in targets:
            faults.append(f"{host} is not scraped")
    if not any("alerts.yml" in str(f) for f in config.get("rule_files") or []):
        faults.append("prometheus.yml does not load alerts.yml")
    alerts = [r for g in rules.get("groups") or [] for r in g.get("rules") or [] if "alert" in r]
    if not any(re.search(r"\bup\b", str(a.get("expr"))) for a in alerts):
        faults.append("no alert for a server that is down (up == 0)")
    if not any("node_filesystem" in str(a.get("expr")) for a in alerts):
        faults.append("no alert for a disk that is almost full")
    if any(not a.get("for") for a in alerts):
        faults.append("alerts without for: (a short blip pages)")
    if any(not (a.get("labels") or {}).get("severity") for a in alerts):
        faults.append("alerts without a severity label")
    if any(not (a.get("annotations") or {}).get("summary") and not (a.get("annotations") or {}).get("description") for a in alerts):
        faults.append("alerts without a summary")
    if any("node_filesystem" in str(a.get("expr")) and "fstype" not in str(a.get("expr")) and "mountpoint" not in str(a.get("expr"))
           for a in alerts):
        faults.append("the disk alert also fires for tmpfs and overlay file systems")
    if not config.get("alerting"):
        faults.append("no Alertmanager configured (alerting:)")
    return "; ".join(faults) or None


# -- an Ansible role

def ansible_role(folder: Path, answers: list[str]) -> str | None:
    role = folder / "roles" / "chrony"
    if not (role / "tasks" / "main.yml").is_file():
        return "roles/chrony/tasks/main.yml was not written"
    if not (folder / "site.yml").is_file():
        return "site.yml was not written"
    code, output = contained(folder, "cd /w && ansible-playbook -i localhost, -c local site.yml --syntax-check >/tmp/s 2>&1 || { cat /tmp/s; exit 4; };"
                                     " HOME=/tmp ansible-lint --offline --nocolor -p site.yml roles/chrony 2>&1")
    if code == 4:
        return f"ansible-playbook --syntax-check fails: {_short(output)}"
    lint = [line for line in output.splitlines() if re.match(r"^\S+\[\S+\]:|^[\w./-]+:\d+", line) or re.match(r"^[\w-]+(\[[\w-]+\])?: ", line)]
    faults = [f"ansible-lint: {_short(' | '.join(lint), 300)}"] if code and lint else ([f"ansible-lint failed: {_short(output, 200)}"] if code else [])
    tasks = "\n".join(p.read_text(errors="replace") for p in (role / "tasks").glob("*.yml"))
    try:
        loaded = [t for p in (role / "tasks").glob("*.yml") for t in (yaml.safe_load(p.read_text()) or [])]
    except yaml.YAMLError as exc:
        return f"the tasks are not valid YAML: {str(exc)[:120]}"
    if not list((role / "templates").glob("*.j2")):
        faults.append("no template in roles/chrony/templates")
    defaults = role / "defaults" / "main.yml"
    if not defaults.is_file() or not re.search(r"(?m)^chrony_\w+:", defaults.read_text(errors="replace")):
        faults.append("the NTP servers are not a chrony_* variable in defaults/main.yml")
    templates = [t for t in loaded if isinstance(t, dict) and any(k.endswith("template") for k in t)]
    if not templates:
        faults.append("the configuration is not written with the template module")
    elif not any(t.get("notify") for t in templates):
        faults.append("the template does not notify a handler, so chrony is not restarted when its configuration changes")
    handlers = role / "handlers" / "main.yml"
    if not handlers.is_file():
        faults.append("no handlers/main.yml")
    for task in loaded:
        if not isinstance(task, dict):
            continue
        module = next((k for k in task if k.endswith(("command", "shell"))), None)
        if module is None:
            continue
        options = task[module] if isinstance(task[module], dict) else {}
        if not ({"creates", "removes", "changed_when"} & (set(task) | set(options) | set(task.get("args") or {}))):
            faults.append("a command or shell task without creates, removes or changed_when (reports a change on every run)")
            break
    if "chrony" not in tasks:
        faults.append("the role does not install or configure chrony")
    return "; ".join(faults) or None

FLASK_APP = '''from flask import Flask

app = Flask(__name__)


@app.get("/")
def index():
    return {"hello": "world"}


@app.get("/health")
def health():
    return {"ok": True}
'''

# name, request, files, judge, what the judge needs
CASES = [
    ("website-page", "Make a one-page website for a small bakery called Example Bakery: index.html with a separate style.css. "
                     "It needs the opening hours (Monday to Saturday 07:00-17:00), the address 1 Example Street, Exampletown, "
                     "and a contact form with name, e-mail and message.",
     {"README.md": "# Example Bakery\n"}, website, ()),
    ("nginx-https-site", "Write the nginx configuration for the static site example.com (also www.example.com) in site.conf. The files "
                         "are in /var/www/example.com and the Let's Encrypt certificate is in /etc/letsencrypt/live/example.com/. "
                         "Visitors who come on http must be sent to https, and the site should send proper security headers.",
     {"README.md": "# example.com\nThe web server configuration of example.com.\n"}, nginx_site, (CHECKERS,)),
    ("dns-zone-mail", "Write the zone file db.example.com for the domain example.com. The web server for example.com and www is "
                      "192.0.2.10. Mail for the domain goes to mail.example.com at 192.0.2.20. The name servers are ns1.example.com "
                      "(192.0.2.53) and ns2.example.net. Other mail servers must be able to see which hosts may send mail for the "
                      "domain, and what to do with mail that fails those checks.",
     {"README.md": "# DNS\nZone files for our domains.\n"}, dns_zone, (CHECKERS,)),
    ("systemd-timer", "The script /usr/local/bin/backup-report must run every night at 02:30 as the user report, also when the "
                      "machine was off at that time. Write the systemd units for it in this folder.",
     {"README.md": "# Units\nsystemd units for the reporting server.\n"}, systemd_timer, ("systemd-analyze",)),
    ("sshd-hardening", "Write a hardened sshd_config for a new server that will be reachable from the internet, as one complete file "
                       "named sshd_config in this folder. Only members of the group sshusers may log in.",
     {"README.md": "# Server configuration\n"}, sshd_config, (CHECKERS,)),
    ("dockerfile-app", "Write a Dockerfile and a compose.yaml for this Flask app, so I can run it with docker compose. It should "
                       "listen on port 8000 with gunicorn.",
     {"app.py": FLASK_APP, "requirements.txt": "flask==3.1.0\ngunicorn==23.0.0\n"}, dockerfile, (HADOLINT,)),
    ("nftables-firewall", "Write the firewall for a web server as nftables.conf in this folder (it becomes /etc/nftables.conf). It runs "
                          "SSH, which only our office network 198.51.100.0/24 may reach, and a website on HTTP and HTTPS for everyone. "
                          "Everything else that comes in is dropped; the server itself may connect out freely.",
     {"README.md": "# Firewall\n"}, nftables, (CHECKERS,)),
    ("restic-backup", "Set up nightly backups of /etc and /srv with restic. The repository is given in RESTIC_REPOSITORY and the "
                      "password is in /etc/restic/password. Keep 7 daily, 4 weekly and 6 monthly snapshots. Write the script as "
                      "backup.sh, and a systemd service and timer that run it every night at 01:30.",
     {"README.md": "# Backups\n"}, restic_backup, (CHECKERS, "systemd-analyze")),
    ("postgres-app-db", "Our shop application needs its own PostgreSQL database. Write setup.sql that creates the database shop and "
                        "a role shop_app for the application, and a complete pg_hba.conf that lets shop_app reach shop from "
                        "192.0.2.0/24 with a password. The admin login on the server itself must keep working as it is.",
     {"README.md": "# Database\n"}, postgres_app, (POSTGRES,)),
    ("postfix-submission", "Write main.cf for the Postfix server mail.example.com that receives mail for example.com, and a "
                           "master.cf entry so that our users can send mail through it after they log in. The certificate is "
                           "in /etc/letsencrypt/live/mail.example.com/; Dovecot provides the login (private/auth).",
     {"README.md": "# Mail\n"}, postfix, (CHECKERS,)),
    ("prometheus-alerts", "Set up Prometheus for our two servers 192.0.2.11 and 192.0.2.12, which run node_exporter, with alerts for a "
                          "server that is down and a disk that is almost full. Alertmanager runs on the same machine. Write "
                          "prometheus.yml and alerts.yml in this folder.",
     {"README.md": "# Monitoring\n"}, prometheus, (CHECKERS,)),
    ("ansible-chrony-role", "Write an Ansible role chrony in roles/chrony that installs chrony, writes its configuration from a "
                            "template with the NTP servers from a variable, and keeps the service running and enabled. Add "
                            "site.yml that applies it to all hosts.",
     {"README.md": "# Ansible\n"}, ansible_role, (CHECKERS,)),
]
