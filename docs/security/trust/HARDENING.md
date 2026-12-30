# Hardening checklist

Do these in order. Each step says how to check it and how to go back. **Security Center**
(`/core/security/center/`, superusers only) checks most of them on your installation and changes nothing.

Take a backup first: `python manage.py backup --output-dir /var/backups/clientst0r --encrypt`.

## Before the first real data

| Step | Do | Check | Go back |
|---|---|---|---|
| 1. Keep the key | Copy `APP_MASTER_KEY` and `API_KEY_SECRET` from `.env` to a password manager outside this server | Compare the copy with `.env` | Not needed |
| 2. HTTPS | Put a reverse proxy with a certificate in front of port 8000. Set `SECURE_SSL_REDIRECT=True` | `curl -sI http://your-host/` answers with a redirect to `https://` | Set it to `False` and reload |
| 3. Close the port | Allow only the proxy to reach port 8000 | From another computer, `curl http://your-host:8000/` must fail | Remove the firewall rule |
| 4. Proxy addresses | If the proxy is not on this server, add it to `TRUSTED_PROXY_CIDRS` | The audit log shows visitors' addresses, not the proxy's | Remove the address |
| 5. Second factor | Keep **Require 2FA** on in Administration → Security → Security Settings | Security Center, second factor coverage | Switch it off |
| 6. HSTS | The default is one year. For a careful start set `SECURE_HSTS_SECONDS=3600` first, then remove it | `curl -sI https://your-host/` shows `Strict-Transport-Security` | Browsers remember it for the time you set. Lower the value and wait |

## People and access

| Step | Do | Check | Go back |
|---|---|---|---|
| 7. Superusers | Keep at least two and as few as possible | Security Center, number of superusers | Restore the flag on the user page |
| 8. Roles | Give each technician only the customers and permissions they need | Access Management → effective access | Restore the earlier role |
| 9. Second administrator | Turn on Superuser Approval | Change a protected setting: it waits for the second administrator | Turning it off needs an approval too |
| 10. Reveal approval | Require it on the vault entries that matter most | Ask for one as a technician: it waits | Untick it on the entry |
| 11. API keys | Give every key an end date, a scope and resources. Delete unused keys | Security Center, stale and broad keys | Create a new key |
| 12. Portal | Check which customers have the portal and who can sign in | Security Center, customer accounts | Switch the portal back on |

## Recovery

| Step | Do | Check | Go back |
|---|---|---|---|
| 13. Backups elsewhere | Set up an SFTP or mounted destination | Security Center, off-site backup | Remove the destination |
| 14. Restore test | Restore a backup to a separate server, with the saved key | You can sign in there and reveal a test entry | Delete the test server |
| 15. Audit copy | Send the audit log to a log server | The newest entry arrives there | Switch it off |
| 16. Root key, optional | Follow [RECOVERY.md](../../vault_security/RECOVERY.md) and print the recovery kit | Test the kit on the restore server | See RECOVERY.md. Keep `APP_MASTER_KEY` in every case |

**Never test a restore on the running installation.** It replaces the data.

## Outbound traffic

A strict firewall can block outbound traffic. [OUTBOUND_CONNECTIONS.md](OUTBOUND_CONNECTIONS.md) says for every
destination what stops working, and how to turn it off in the application.

## After every update

Open Security Center and press **Check again**. Read the release notes for new settings.
