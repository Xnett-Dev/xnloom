---
name: mail-server
description: "Set up or fix a small mail server with Postfix and Dovecot: TLS, authenticated submission, no open relay, IMAP, and the DNS records (MX, SPF, DKIM, DMARC, PTR) that decide whether mail is delivered, with postfix check, postconf and doveconf."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: Mail
  permissions: "read, edit, run"
  requires: ["dns"]
  triggers: ["postfix", "dovecot", "mail server", "mailserver", "e-postserver", "smtp", "imap", "main.cf", "master.cf", "dovecot.conf", "opendkim", "rspamd", "open relay", "submission", "mail queue", "mailq", "bounced", "lands in spam"]
  references: "Own text, informed by the Postfix and Dovecot documentation and RFC 5321, 6409, 8314, 7208, 6376 and 7489. Nothing copied."
---
# A small mail server

Templates (read_skill, file=...): `templates/main.cf.txt` (save as `main.cf`), `templates/master-submission.cf.txt`, `templates/dovecot.conf` (Dovecot 2.4; its header lists the 2.3 names).
Running your own mail is hard to get delivered: tell the user that a hosted service is simpler, and that many home and cloud
networks block port 25. The DNS side (MX, SPF, DKIM, DMARC) is in the dns skill.

## Method
1. **Names first:** the host name (`myhostname`, e.g. `mail.example.com`) has an A record, and the server's IP has a PTR record back to
   that same name (set by whoever owns the IP). Without it big providers reject or junk the mail.
2. **Postfix (`main.cf`):** `myhostname`, `mydomain`, `myorigin = $mydomain`, `mydestination` = only names delivered locally,
   `mynetworks = 127.0.0.0/8 [::1]/128`. Relay rule: `smtpd_relay_restrictions = permit_mynetworks, permit_sasl_authenticated,
   reject_unauth_destination`. Without `reject_unauth_destination` you run an open relay.
3. **TLS:** `smtpd_tls_cert_file` (fullchain) and `smtpd_tls_key_file`, `smtpd_tls_security_level = may` on port 25 (other servers),
   `smtp_tls_security_level = may` outbound. Old protocols off: `smtpd_tls_protocols = >=TLSv1.2`.
4. **Users send on 587 (submission) or 465 (submissions)** in `master.cf`, with `smtpd_tls_security_level=encrypt`,
   `smtpd_sasl_auth_enable=yes` and only `permit_sasl_authenticated,reject` as client restrictions. Never authentication on port 25.
5. **Dovecot:** run `dovecot --version` first: 2.4 files start with `dovecot_config_version`, 2.3 files do not. IMAP on 993 only
   (`ssl = required`), the mailbox path (2.4 `mail_driver`/`mail_path`, 2.3 `mail_location`), and the auth socket Postfix uses:
   `service auth { unix_listener /var/spool/postfix/private/auth { mode = 0660 user = postfix group = postfix } }`.
6. **DKIM** signing with OpenDKIM or rspamd; publish the key at `SELECTOR._domainkey`. Then SPF and DMARC (start `p=none`).
7. Firewall: 25, 587 (or 465) and 993 open; nothing else for mail.

## Common mistakes
- `mynetworks` with a whole network or `0.0.0.0/0`: an open relay within hours.
- `mydestination` containing a virtual domain as well as `virtual_mailbox_domains`: mail loops ("mail for X loops back to myself").
- Certificate without the chain; MX pointing to a CNAME; no PTR.
- Editing `main.cf` and not running `postfix reload`.

## Verify before you say it is done
Run each check that is installed. When a check program is missing and `podman` does not work here either, do not install
packages or hunt for a way around it: finish the work, give the user the exact command to run, and say it was not run.
1. `postfix check` prints nothing; `postconf -n` shows the values you meant (check `smtpd_relay_restrictions` and `mynetworks`);
   `postconf -M` lists the submission service. `doveconf -n` prints the config without errors.
2. Relay test from outside: sending to another domain without logging in must be refused (`Relay access denied`).
3. `openssl s_client -connect mail.example.com:587 -starttls smtp` and `openssl s_client -connect mail.example.com:993` show the chain.
4. Logs: `journalctl -u postfix -n 50` or `/var/log/maillog`; `postqueue -p` for stuck mail.
5. DNS: `dig +short MX example.com`, `dig +short TXT example.com`, `dig +short TXT _dmarc.example.com`, `dig -x IP`.
Report what each printed.
