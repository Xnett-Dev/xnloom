---
name: dns
description: "Set up and debug DNS: authoritative zones with BIND or NSD, a caching resolver with Unbound, records for web and mail (MX, SPF, DKIM, DMARC), DNSSEC basics, and checks with named-checkzone and dig."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Networking
  permissions: "read, edit, run"
  triggers: ["dns", "zone file", "zonefile", "bind9", "named.conf", "named-checkzone", "nsd", "unbound.conf", "unbound dns", "dns resolver", "caching resolver", "nslookup", "aaaa record", "cname", "mx record", "txt record", "spf", "dkim", "dmarc", "dnssec", "soa record", "ptr record", "reverse dns", "nameserver", "navneserver", "name server", "dns server"]
  references: "Own text, informed by RFC 1034/1035, RFC 2308 (negative caching), RFC 7208 (SPF), RFC 6376 (DKIM), RFC 7489 (DMARC) and the BIND 9, NSD and Unbound manuals. Nothing copied."
---
# DNS

Templates (read_skill, file=...): `templates/db.example.com.txt` (a zone; save it as `db.example.com`), `templates/named.conf.local.txt`, `templates/unbound.conf`.
Authoritative server = answers for your zones (BIND, NSD). Resolver = looks names up for clients (Unbound). Keep the two roles apart.

## A zone file, step by step
1. `$TTL 3600` and `$ORIGIN example.com.` at the top. Names without a final dot get the origin added: `mail` = `mail.example.com.`,
   but `mail.example.com` (no dot) becomes `mail.example.com.example.com.`. Full names always end with a dot.
2. One SOA: primary name server, the contact with the `@` written as a dot (`hostmaster.example.com.`), serial `YYYYMMDDnn`,
   refresh 3600, retry 900, expire 1209600, minimum (negative TTL) 300.
3. At least two NS records, on different networks. A name server inside the zone needs its own A/AAAA record (glue).
4. Hosts: A (IPv4) and AAAA (IPv6). `www` may be a CNAME to the apex, but the apex itself can never be a CNAME, and a name with a
   CNAME has no other records. NS and MX targets must be names with A/AAAA records, never CNAMEs and never IP addresses.
5. Mail: `@ MX 10 mail.example.com.` and an A record for `mail`.
   - SPF: exactly one TXT at the apex: `"v=spf1 mx -all"` (or `ip4:192.0.2.20 -all`). Two SPF records break both. `~all` while testing.
   - DKIM: TXT at `SELECTOR._domainkey` with the public key the mail server made (`v=DKIM1; k=rsa; p=...`). Split long keys into
     several quoted strings in one record.
   - DMARC: TXT at `_dmarc`: `"v=DMARC1; p=quarantine; rua=mailto:dmarc@example.com"`. Start with `p=none` to watch, then tighten.
   - Reverse DNS (PTR) for the mail server's IP is set by whoever owns the IP range; ask the provider.
6. Raise the serial on every change, or secondaries never see it.

## Resolver (Unbound)
Listen only on the addresses clients use, `access-control` only for your networks (an open resolver gets abused), `harden-glue`,
`harden-dnssec-stripped`, DNSSEC validation with `auto-trust-anchor-file`. Test with `unbound-checkconf`.

## DNSSEC basics
Sign the zone in the server (BIND `dnssec-policy default;` with `inline-signing yes;`), then publish the DS record at the registrar.
A DS at the registrar without a signed zone, or an expired signature, makes the whole domain disappear for validating resolvers.

## Common mistakes
- Missing final dot on a full name, forgetting the serial, a CNAME at the apex or beside other records.
- TTL 86400 right before a move: lower it a day in advance.
- Testing against a cache: ask the authoritative server directly with `@`.

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
1. `named-checkzone example.com db.example.com` must end in `OK`, and `named-checkconf` print nothing.
   NSD: `nsd-checkzone example.com db.example.com`, `nsd-checkconf nsd.conf`. Unbound: `unbound-checkconf`.
   Without them on the machine: `podman run --rm -v "$PWD":/w:ro,Z docker.io/library/alpine:3 sh -c "apk add -q bind && named-checkzone example.com /w/db.example.com"`.
2. After loading: `dig @SERVER example.com SOA +norec` (the new serial, the `aa` flag), `dig @SERVER example.com MX`,
   `dig +short TXT example.com`, `dig +short TXT _dmarc.example.com`, `dig -x ADDRESS` for PTR.
3. From outside: `dig +trace example.com`; DNSSEC: `dig +dnssec example.com` shows `ad` on a validating resolver, and `delv example.com`.
Quote the lines that prove it. Changes are seen by others only after the old TTL runs out.
