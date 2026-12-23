# Installation

## What is built

| System | Packages | Parts |
|---|---|---|
| Fedora 45, x86-64 | `xnloom`, `xnloom-desktop` (RPM) | command line, terminal interface, local server, desktop app |
| AlmaLinux / RHEL 10, x86-64 | `xnloom` (RPM) | command line, terminal interface, local server |
| Debian 13, Ubuntu 24.04 and 26.04, amd64 | `xnloom`, `xnloom-desktop` (.deb, one pair for each release) | command line, terminal interface, local server, desktop app |
| anything with Python 3.12 or newer | from source | command line and server; see [Development](development.md) |

AppImage, Flatpak, macOS and Windows builds are not made yet. Nothing in the design ties xnloom to Linux: the server is
Python, the terminal interface is Rust, and the desktop app is Tauri, which builds for macOS and Windows as well. Those builds are
not tested, so they are not offered.

The packages carry their own Python libraries and need no development tools. `xnloom` needs `bubblewrap` for the sandbox and
recommends `ripgrep` (fast search) and `git-core` (the Git tools); `xnloom-desktop` needs `webkit2gtk4.1`. The .deb packages
need the same from Debian and Ubuntu (`bubblewrap`, `libwebkit2gtk-4.1-0`; `ripgrep` and `git` recommended), and the Python of
the release they were built for: a package for Ubuntu 24.04 does not install on Debian 13, and the other way round.

## Install

For the [0.1.0a6 alpha](https://github.com/Xnett-Dev/xnloom/releases/tag/v0.1.0a6), use a fresh download folder. Choose the two files for your distribution from the same
release, or only the core package on EL10. For a terminal-only installation, omit the desktop package.
Check the files against SHA256SUMS before installation. The download names use dots where the package
manager displays a tilde. A historical development package may sort above an alpha. Check the proposed
transaction before continuing and back up your data. Avoid forcing a downgrade.

### Verify the download

Get `xnloom-release-key.asc`, `SHA256SUMS` and `SHA256SUMS.asc` from the same release as your packages.
Use a fresh directory. Check that the key file contains a single primary key with this fingerprint.

```text
AA97 8CE8 6CF1 B58B E83E  955C BA90 F1D4 4254 4BEC
```

```sh
gpg --show-keys --fingerprint xnloom-release-key.asc
```

Stop if the fingerprint differs. With GnuPG installed, verify the signed checksum list and the files you downloaded.

```sh
gpg --dearmor --output xnloom-release.gpg xnloom-release-key.asc
gpgv --keyring "$PWD/xnloom-release.gpg" SHA256SUMS.asc SHA256SUMS
sha256sum --check --ignore-missing SHA256SUMS
```

Require a good signature and an `OK` line for **every** package you intend to install. Missing files are skipped.
Each RPM carries an embedded signature. The DEB files have separate signatures. To check one directly,
download its matching `.asc` file and run, for example,

```sh
gpgv --keyring "$PWD/xnloom-release.gpg" xnloom_0.1.0.a6-10.debian13_amd64.deb.asc xnloom_0.1.0.a6-10.debian13_amd64.deb
```

### Install the packages

Run the command for your system in that folder.

| System | Command |
|---|---|
| Fedora 45 | `sudo dnf install ./xnloom-*.fc45.x86_64.rpm` |
| EL10 | `sudo dnf install ./xnloom-*.el10.x86_64.rpm` |
| Debian 13 | `sudo apt install ./xnloom*.debian13_amd64.deb` |
| Ubuntu 24.04 | `sudo apt install ./xnloom*.ubuntu24.04_amd64.deb` |
| Ubuntu 26.04 | `sudo apt install ./xnloom*.ubuntu26.04_amd64.deb` |

Some minimal Ubuntu images exclude documentation during installation. The original DEB includes
`THIRD-PARTY.txt`. Use `dpkg-deb -x` with the package file and an empty destination to inspect its
`usr/share/doc` folder.

Then run these commands as your own user.

```sh
xnloom setup                                            # finds model servers on this computer and adds them
xnloom doctor                                           # checks the installation, each provider and the sandbox
```

On a system whose root is read-only (Silverblue, Kinoite, Bazzite) install it in a toolbox or distrobox with Fedora 45, and
export the desktop app from there (`distrobox-export --app xnloom`). In such a container bubblewrap often cannot start; commands
are then asked about every time instead of running in the sandbox.

## Start

| | |
|---|---|
| `xnloom` | the terminal interface, in the folder you start it in |
| `xnloom chat "question"` | one answer on the command line; `--json` prints every event |
| the desktop app | from the application menu; it starts the local server when it is not running |
| `xnloom serve` | the local server in the foreground, to see what it says |

The server keeps running when the window or terminal closes, so long work goes on; `xnloom stop` ends it.

On a desktop with a tray (KDE, COSMIC, Xfce, or GNOME with the AppIndicator extension) the desktop app puts its icon there,
with Open xnloom and Quit xnloom. A desktop without a tray shows nothing, and the app works the same.

## Connect to a model or a harness

- A model server on this computer or the network: `xnloom provider add <name> --kind ollama --url http://host:11434`. See the
  [guide](guide.md#providers) for every kind.
- A service: `xnloom provider add anthropic` (or `openai`, `gemini`, `mistral`, `openrouter`); it asks for the key and keeps it
  in the system's keyring.
- Another harness, such as one run by your organisation: `xnloom connect <name> https://harness.example.org --user you`. The
  desktop app has the same under Settings > Connections. See [Standalone and connected](guide.md#standalone-and-connected).

## Your phone and other devices

Your phone reaches xnloom through Tailscale, or through a TLS proxy of your own on a private network or a VPN; the guide's
[On your phone](guide.md#on-your-phone) says how to use it. Never make it reachable from the internet.

### With Tailscale

Turn on MagicDNS and HTTPS Certificates in the [Tailscale admin console](https://login.tailscale.com/admin/dns), let your user
change what Tailscale serves (`sudo tailscale set --operator=$USER` on Linux), then `xnloom device tailscale on` or Settings >
Devices > Use Tailscale. xnloom checks that Tailscale is signed in and can give this computer an https name, runs

```
tailscale serve --bg --https=443 http://127.0.0.1:<port>
```

and writes to `config.yaml`:

```yaml
network:
  tailscale: true
  tailscale_url: https://build-box.tailnet-name.ts.net/   # what the phone opens
  tailscale_port: 8791                                   # xnloom's listener for Tailscale, on 127.0.0.1 only
```

A running server starts that listener at once; `xnloom serve` starts it with the server. Nothing is opened in the firewall:
tailscaled passes the requests on over 127.0.0.1. Every request on that listener is treated as another device's, whatever it
says, so the server's own token is never good there, and a device may only what a phone may. The headers tailscaled adds
(`X-Forwarded-For`, `Tailscale-User-Login` and the like) are only shown and used to count wrong attempts, never trusted; a
request without the two that tailscaled always sets (`X-Forwarded-Host`, `X-Forwarded-Proto: https`) is refused. xnloom
opens its listener before it points Tailscale at it, and turning Tailscale off ends the requests through it that are open.

xnloom never uses Funnel, which would put the address on the public internet: it refuses to set itself up or to start when
Funnel is on for its address, and refuses every request marked as one from Funnel. When port 443 of the computer serves
something else, `--https-port 8443` takes another; xnloom's entry at the port it had before goes, so there is one way in.
`xnloom device tailscale off` removes xnloom's entries only.

Tailscale and your own proxy can be on at the same time; each keeps its own address, and a page from one cannot use the other.

### Through your own proxy

xnloom needs to know three things, in `config.yaml`:

```yaml
network:
  host: 127.0.0.1                          # where xnloom listens; the proxy runs on this computer
  port: 8790                               # a fixed port, for the proxy
  public_url: https://harness.example.org/xnloom/   # what the phone opens; https
  trusted_proxies: ["127.0.0.1", "::1"]    # whose X-Forwarded-For is believed (the default)
```

or the same once on the command line: `xnloom serve --port 8790 --public-url https://harness.example.org/xnloom/`. Then
`xnloom stop` and start it again. When the proxy runs on another machine, xnloom listens on an address that machine reaches
(`host: 192.0.2.5`) and `trusted_proxies` names the proxy (`[192.0.2.1]`): xnloom refuses requests from anywhere else, and
does not start on a network address without `public_url` and `trusted_proxies`. `X-Forwarded-For` is believed only from the
addresses in `trusted_proxies`. Let the firewall open the port to the proxy only.

It stays one server, with your sessions and project folders: this computer's own clients (the desktop app, also when it reaches
this computer through an SSH tunnel, `xnloom serve --background` and the command line) keep using it on 127.0.0.1 with the
server's token, and keep their terminals. When `host` is an address of the network, xnloom also listens on a port of 127.0.0.1
for them, and `server.json` in the data folder names that one. Through the proxy, only paired devices get in. With the proxy
on another machine:

```yaml
network:
  host: 192.0.2.5                          # this computer's address that the proxy reaches (not 0.0.0.0)
  port: 8790
  public_url: https://xnloom.example.org/  # a host name of its own; path /
  trusted_proxies: ["192.0.2.1/32"]        # the proxy's address, and nothing else
```

and on the proxy `proxy_pass http://192.0.2.5:8790;` in `location / { ... }`, with the headers of the example below.

xnloom can be served at its own host name (`https://xnloom.example.org/`, the better choice) or under a path of another one
(`https://harness.example.org/xnloom/`); every address in the app is relative. On a shared host name, every other page under
that name can read what the browser keeps for xnloom, so use a path only when you trust the rest of that host.

An nginx example, with the proxy on the same computer:

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name harness.example.org;
    ssl_certificate     /etc/ssl/harness.example.org/fullchain.pem;
    ssl_certificate_key /etc/ssl/harness.example.org/privkey.pem;

    location = /xnloom { return 301 /xnloom/; }
    location /xnloom/ {
        proxy_pass http://127.0.0.1:8790/;            # the slash at the end takes /xnloom away
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;  # needed: it tells xnloom the request is from another device
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
        proxy_buffering off;                          # answers stream as server-sent events
        proxy_read_timeout 1h;
        client_max_body_size 40m;                     # pictures in a message
    }
}
```

For a host name of its own, use `location / { proxy_pass http://127.0.0.1:8790; ... }` and `public_url:
https://xnloom.example.org/`. The proxy must set `X-Forwarded-For` (above): xnloom takes a request without it, from
127.0.0.1, for one of this computer's own clients. Check with `xnloom doctor`; its `network` line says what is set.

### Nginx Proxy Manager and WireGuard, step by step

The proxy on another machine of your network (here 198.51.100.5), xnloom on the computer at 192.0.2.10, and WireGuard (for
example wg-easy) to reach your network from outside.

1. **A name.** Give xnloom a host name that points at the proxy, such as `xnloom.home.example`: in your local DNS (Pi-hole,
   your router) or as a private record. It needs no record on the internet.
2. **xnloom.** In `config.yaml`, then `xnloom stop` and start it again:

   ```yaml
   network:
     host: 192.0.2.10                       # the computer's address on your network
     port: 8790
     public_url: https://xnloom.home.example/
     trusted_proxies: ["198.51.100.5/32"]   # the proxy, and nothing else
   ```

3. **Firewall.** Open port 8790 on the computer for the proxy's address only.
4. **Certificate.** In Nginx Proxy Manager, a Let's Encrypt certificate for the name with a DNS challenge: it works for a
   name that is only on your network.
5. **Proxy host.** Domain `xnloom.home.example`, scheme `http`, forward to `192.0.2.10` port `8790`, Websockets Support off
   (xnloom uses none), the certificate above with Force SSL. Under Advanced:

   ```nginx
   location / {
       proxy_pass http://192.0.2.10:8790;
       proxy_set_header Host $host;
       proxy_set_header X-Forwarded-For $realip_remote_addr;
       proxy_set_header X-Real-IP $realip_remote_addr;
       proxy_set_header X-Forwarded-Proto $scheme;
       proxy_set_header X-Forwarded-Host $host;
   }
   ```

   Why: Nginx Proxy Manager's own settings believe an `X-Real-IP` that a client on your network sends, so a device could
   give itself any address. `$realip_remote_addr` is the address the connection really came from. Answers stream as
   server-sent events with `X-Accel-Buffering: no` and a sign of life every 15 seconds, so the rest of Nginx Proxy Manager's
   settings do as they are.
6. **Only your own networks.** Give the proxy host an access list that allows your network and the VPN's addresses and denies
   everything else, or keep the proxy unreachable from the internet. Never forward a port of your router to it.
7. **The phone.** WireGuard on the phone, with your local DNS server as its DNS, opens `https://xnloom.home.example/`. Pair it with
   Make a code (Settings > Devices on the computer).

## Version, upgrade and rollback

`xnloom version` shows the version; the desktop app shows it in the Context panel, and also that of a remote harness.

Upgrade with `sudo dnf upgrade ./xnloom-<new>.rpm` (Debian and Ubuntu: `sudo apt install ./xnloom_<new>.deb`). The database is migrated when the server starts: first it is copied next to
itself (`xnloom.v<old>.backup.db`), then each step runs once, in one transaction. A program refuses a database written by a
newer version, so it never damages one it does not understand.

Before an upgrade:

```
xnloom stop
xnloom backup                       # sessions, memory, settings and skills in one file; never keys
```

After it the next command starts the new server. A desktop window that was open finds it by itself, with a new address and key.

To go back, install the older package (`sudo dnf downgrade ./xnloom-<old>.rpm`, or `sudo apt install --allow-downgrades
./xnloom_<old>.deb`) and put the backup back with
`xnloom restore <file>`, which saves what is there first.

## Update channels

A harness can offer more than one version of itself, such as `stable` and `development`. A connection chooses one
(`xnloom connect <name> --channel development`, or Settings > Connections), and the app shows the channel in use. A
standalone installation has the one version that is installed.

## Remove

`sudo dnf remove xnloom xnloom-desktop` (or `sudo apt purge xnloom xnloom-desktop`) leaves your data. Remove `~/.config/xnloom` and `~/.local/share/xnloom` too to take
everything away, and the keys of the service `xnloom` from the keyring.
