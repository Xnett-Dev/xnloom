---
name: reverse-proxy-tls
description: "Serve a site or put an app behind nginx or Caddy with HTTPS: TLS certificates with certbot or ACME, redirect to HTTPS, security headers, proxy headers, WebSockets, and checks with nginx -t and openssl."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Web Servers
  permissions: "read, edit, run"
  triggers: ["nginx", "caddy", "caddyfile", "reverse proxy", "proxy_pass", "https", "tls", "ssl", "certbot", "letsencrypt", "let's encrypt", "acme", "certificate", "sertifikat", "hsts", "security headers", "server block", "virtual host", "vhost"]
  references: "Own text, informed by the nginx and Caddy documentation, RFC 6797 (HSTS) and the Mozilla server-side TLS recommendations (intermediate profile). Nothing copied."
---
# Reverse proxy and TLS

Templates (load with read_skill, file=...): `templates/nginx-static-site.conf`, `templates/nginx-reverse-proxy.conf`, `templates/Caddyfile.txt` (save as `Caddyfile`).
Caddy gets and renews certificates by itself; choose it when the user has no web server yet. With nginx use certbot.

## Method
1. Find what is there: `nginx -V` (version, modules), `ls /etc/nginx/conf.d /etc/nginx/sites-enabled`, which ports listen (`ss -ltnp`).
   Add one file per site; do not rewrite `nginx.conf`.
2. Port 80: one `server` that only answers ACME (`/.well-known/acme-challenge/`) and sends everything else to HTTPS with
   `return 301 https://$host$request_uri;`.
3. Port 443: `listen 443 ssl;` and `http2 on;` (older nginx: `listen 443 ssl http2;`), `server_name`, `ssl_certificate` = the
   **fullchain** file, `ssl_certificate_key` = the private key. `ssl_protocols TLSv1.2 TLSv1.3;` nothing older.
4. Headers in the `server` block, each with `always` (otherwise error pages lack them):
   `Strict-Transport-Security "max-age=31536000; includeSubDomains"`, `X-Content-Type-Options "nosniff"`,
   `X-Frame-Options "DENY"` (or CSP `frame-ancestors`), `Referrer-Policy "strict-origin-when-cross-origin"`, a `Content-Security-Policy`.
   `server_tokens off;` hides the version.
5. Proxy to an app: `proxy_pass http://127.0.0.1:PORT;` plus `proxy_set_header Host $host;`, `X-Real-IP $remote_addr`,
   `X-Forwarded-For $proxy_add_x_forwarded_for`, `X-Forwarded-Proto $scheme`. WebSockets also need `proxy_http_version 1.1;`,
   `Upgrade $http_upgrade` and `Connection "upgrade"`. The app listens on 127.0.0.1 only, and trusts forwarded headers only from the proxy.
6. Certificate: `certbot certonly --webroot -w /var/www/letsencrypt -d example.com -d www.example.com` (or `--nginx`), then
   `certbot renew --dry-run`. A wildcard needs the DNS challenge. The name must already point to this server (`dig +short example.com`).

## Common mistakes
- `add_header` in a `location` removes every `add_header` of the `server` block for that location. Repeat them or keep them in one place.
- `ssl_certificate` pointing at `cert.pem` instead of `fullchain.pem`: browsers may accept it, phones and `curl` fail.
- `proxy_pass http://127.0.0.1:8080/;` with a trailing slash changes the path the app sees. Know which one you want.
- HSTS with `preload` or `includeSubDomains` before every subdomain has HTTPS locks users out for a year.
- `if` inside `location` for rewrites; use `return` or `try_files`.
- Forgetting `client_max_body_size` for uploads (default 1 MB → 413).

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
1. `nginx -t` (or `caddy validate --config Caddyfile`). It must say `syntax is ok` and `test is successful`. Only then `systemctl reload nginx`.
   Without nginx on the machine: `podman run --rm -v "$PWD":/w:ro,Z docker.io/library/nginx:stable nginx -t -c /w/nginx.conf`
   with a small `nginx.conf` that includes the site file (test certificates are needed at the configured paths).
2. `curl -sI http://example.com` gives 301 to https; `curl -sI https://example.com` gives 200 and every header above.
3. `openssl s_client -connect example.com:443 -servername example.com </dev/null` shows the full chain and `Verify return code: 0`;
   `-tls1_1` must fail. `testssl.sh example.com` when it is installed.
Report the exact output lines that prove it. A config that was not tested is not done.
