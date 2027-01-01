# Outbound connections

Every connection that Clientst0r can start, from the server or from the browser of a user. This page is generated from
`security/trust/inputs/connections.json`; edit that file and run `python3 scripts/security/outbound_doc.py`.

* Reviewed version: 3.17.939, commit [`aac8b58d0698`](https://github.com/agit8or1/clientst0r/tree/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9).
* **On after installation** means that nobody has to turn it on. It still waits for its trigger: the password
  check, for example, does nothing until a password is stored.
* "Partial" means that the entry comes from reading the source. "Verified" means that the attempt was also seen on a
  throwaway installation, described at the end.
* Use the search of your browser or `grep` on this file to find a host, a feature or a data type.

The review found no component that reports usage, errors or customer data to the project by itself. It covered the source
and the names of the locked Python requirements of this version; none was seen in the scenarios below either. The hosts that
do answer a request see what every web server sees: the address of the server or user, and the time.

## Overview

| Connection | Destination | On after installation | Status |
|---|---|---|---|
| [update-check](#update-check) | https://api.github.com and https://raw.githubusercontent.com, TCP 443 | Yes | Verified |
| [update-apply](#update-apply) | https://github.com (git), https://pypi.org and https://files.pythonhosted.org (pip), https://raw.githubusercontent.com (fallback script), TCP 443 | No | Partial |
| [install-dependencies](#install-dependencies) | Your Linux package mirrors (HTTP 80 or HTTPS 443); https://pypi.org, https://files.pythonhosted.org, https://registry.npmjs.org, https://github.com, container registries (docker.io, ghcr.io), TCP 443 | Yes | Partial |
| [mobile-build-tools](#mobile-build-tools) | https://deb.nodesource.com, https://registry.npmjs.org, https://expo.dev, TCP 443 | No | Partial |
| [server-package-check](#server-package-check) | Your configured Linux package mirrors, HTTP 80 or HTTPS 443 | No | Partial |
| [geoip-database](#geoip-database) | https://download.db-ip.com, TCP 443 | Yes | Verified |
| [geoip-online-lookup](#geoip-online-lookup) | https://api.db-ip.com, TCP 443 | No | Partial |
| [breached-password-server](#breached-password-server) | https://api.pwnedpasswords.com, TCP 443 | Yes | Verified |
| [breached-password-browser](#breached-password-browser) | https://api.pwnedpasswords.com from the browser of the user, TCP 443 | Yes | Partial |
| [python-package-audit](#python-package-audit) | https://pypi.org, TCP 443 | Yes | Verified |
| [snyk](#snyk) | https://api.snyk.io and other Snyk addresses chosen by its tool; for a container scan the registry of the image an administrator entered; https://registry.npmjs.org for the version check, TCP 443 | No | Partial |
| [audit-external-copy](#audit-external-copy) | Your log server: syslog over TLS (default TCP 6514), HTTPS or Splunk HEC | No | Partial |
| [geocoding-openstreetmap](#geocoding-openstreetmap) | https://nominatim.openstreetmap.org, TCP 443 | Yes | Partial |
| [map-tiles](#map-tiles) | https://*.tile.openstreetmap.org from the browser of the user, TCP 443 | Yes | Partial |
| [google-maps](#google-maps) | https://maps.googleapis.com from the server; https://www.google.com/maps/embed from the browser, TCP 443 | No | Partial |
| [satellite-images](#satellite-images) | https://api.mapbox.com and https://dev.virtualearth.net, TCP 443 | No | Partial |
| [property-records](#property-records) | https://app.regrid.com, https://api.gateway.attomdata.com, https://opendata.coj.net, TCP 443 | Depends | Partial |
| [dispatch-routing](#dispatch-routing) | The OSRM routing server you enter, HTTP or HTTPS | No | Partial |
| [diagram-editor](#diagram-editor) | https://embed.diagrams.net from the browser of the user, TCP 443 | Yes | Partial |
| [diagram-pictures](#diagram-pictures) | https://exp.diagrams.net, TCP 443 | No | Partial |
| [background-pictures](#background-pictures) | https://images.unsplash.com and https://picsum.photos from the browser of the user, TCP 443 | No | Partial |
| [browser-extension](#browser-extension) | The server address the user enters, HTTPS 443 | No | Partial |
| [mobile-app](#mobile-app) | The server address the user enters, HTTPS 443; the push service of Expo, https://exp.host, for a push address | No | Partial |
| [mail-smtp](#mail-smtp) | Your mail server, SMTP (default TCP 587 with STARTTLS; TLS and other ports can be set) | No | Partial |
| [mail-imap](#mail-imap) | The mailbox server you enter, IMAP over TLS (default TCP 993) | No | Partial |
| [mail-microsoft-graph](#mail-microsoft-graph) | https://graph.microsoft.com and https://login.microsoftonline.com, TCP 443 | No | Partial |
| [mobile-push](#mobile-push) | https://exp.host/--/api/v2/push/send, TCP 443; Expo passes it on to Google or Apple | No | Partial |
| [web-push](#web-push) | https://fcm.googleapis.com, https://*.push.services.mozilla.com, https://*.push.apple.com, https://*.notify.windows.com, TCP 443 | No | Partial |
| [sms](#sms) | https://api.twilio.com, https://api.plivo.com, https://rest.nexmo.com, https://api.telnyx.com, TCP 443 | No | Partial |
| [telephony](#telephony) | https://api.twilio.com, TCP 443 | No | Partial |
| [webhooks](#webhooks) | The address you enter, HTTP or HTTPS | No | Partial |
| [partner-ticket-share](#partner-ticket-share) | The address of a partner you enter, HTTPS | No | Partial |
| [bug-report](#bug-report) | https://api.github.com from the server, or https://github.com in the browser, TCP 443 | No | Partial |
| [website-monitoring](#website-monitoring) | The sites you add, HTTP or HTTPS | No | Verified |
| [wan-ping](#wan-ping) | The WAN addresses you add, ICMP | No | Partial |
| [domain-discovery](#domain-discovery) | DNS servers of the system (port 53); https://data.iana.org; the registry server it names; https://mta-sts.<domain>; the domain itself on TCP 443 | No | Verified |
| [kb-link-check](#kb-link-check) | Sites linked from published articles, HTTP or HTTPS | Yes | Verified |
| [network-config-backup](#network-config-backup) | Network devices you add, SSH (default TCP 22) | No | Partial |
| [site-collector](#site-collector) | Your Clientst0r server, HTTPS 443; devices on the site network (ping, name lookup) | No | Partial |
| [firmware-check](#firmware-check) | https://fw-update.ubnt.com, TCP 443 | No | Partial |
| [warranty-lookup](#warranty-lookup) | https://apigtwb2c.us.dell.com, https://warranty.api.hp.com, https://supportapi.lenovo.com, TCP 443 | No | Partial |
| [hardware-catalogue](#hardware-catalogue) | https://github.com/netbox-community/devicetype-library, TCP 443 | No | Partial |
| [article-library](#article-library) | https://raw.githubusercontent.com, TCP 443 | No | Partial |
| [sso-ldap](#sso-ldap) | Your directory server, LDAPS 636 or LDAP 389 with StartTLS | No | Partial |
| [sso-entra](#sso-entra) | https://login.microsoftonline.com, https://graph.microsoft.com, TCP 443 | No | Partial |
| [sso-openid](#sso-openid) | The identity provider you enter, HTTPS 443 | No | Partial |
| [psa-sync](#psa-sync) | The address of your PSA: Autotask, ConnectWise Manage, HaloPSA, Kaseya BMS, Syncro, Freshservice, Zendesk, ITFlow, RangerMSP, Alga PSA; HTTPS 443 | No | Partial |
| [rmm-sync](#rmm-sync) | The address of your RMM: Atera, ConnectWise Automate and RMM, Datto, N-able N-central and N-sight, Kaseya VSA, MeshCentral (WebSocket), NinjaOne, Pulseway, Syncro, Tactical RMM; HTTPS 443 | No | Partial |
| [rem0te](#rem0te) | The address of your Rem0te server, HTTPS | No | Partial |
| [agit8or-connect](#agit8or-connect) | The approved address of a paired application, HTTPS (443, or another port two administrators approved) | No | Partial |
| [microsoft365-tenant](#microsoft365-tenant) | https://graph.microsoft.com, https://login.microsoftonline.com, TCP 443 | No | Partial |
| [microsoft365-administration](#microsoft365-administration) | https://graph.microsoft.com, https://login.microsoftonline.com, TCP 443 | No | Partial |
| [microsoft365-documents](#microsoft365-documents) | https://graph.microsoft.com, https://login.microsoftonline.com and the SharePoint and OneDrive addresses of the tenant, TCP 443 | No | Partial |
| [office-editor](#office-editor) | The ONLYOFFICE or Collabora server you set up, HTTPS; the managed installation also uses docker.io, https://www.collaboraoffice.com and package mirrors | No | Partial |
| [network-controllers](#network-controllers) | https://api.ui.com or your UniFi controller, your Omada controller, https://*.gwn.cloud; HTTPS | No | Partial |
| [mdm](#mdm) | https://graph.microsoft.com (Intune), your Jamf address, your Kandji address, https://api-business.apple.com, https://androidmanagement.googleapis.com, https://oauth2.googleapis.com; TCP 443 | No | Partial |
| [backup-monitoring](#backup-monitoring) | The address of your Veeam, Proxmox Backup Server or Comet server, HTTPS | No | Partial |
| [defender-alerts](#defender-alerts) | https://api.security.microsoft.com, https://login.microsoftonline.com, TCP 443 | No | Partial |
| [google-licences](#google-licences) | https://licensing.googleapis.com, https://oauth2.googleapis.com, TCP 443 | No | Partial |
| [data-imports](#data-imports) | https://api.itglue.com, your Hudu and ITFlow addresses, https://app.atera.com, Autotask, ConnectWise, Halo, SuperOps and Syncro addresses, HTTPS 443 | No | Partial |
| [offhost-backup](#offhost-backup) | Your backup server, SFTP (default TCP 22), or a mounted folder | No | Partial |
| [accounting](#accounting) | https://quickbooks.api.intuit.com, https://oauth.platform.intuit.com, https://api.xero.com, https://identity.xero.com, TCP 443 | No | Partial |
| [payments](#payments) | https://api.stripe.com, https://api.gocardless.com, https://api-sandbox.gocardless.com, TCP 443 | No | Partial |
| [tax-rates](#tax-rates) | https://rest.avatax.com, https://sandbox-rest.avatax.com, https://api.taxjar.com, https://api.sandbox.taxjar.com, TCP 443 | No | Partial |
| [distributors](#distributors) | https://api.pax8.com, https://api.ingrammicro.com, https://apis.tdsynnex.com, TCP 443 | No | Partial |
| [threat-feeds](#threat-feeds) | Public sources over HTTPS 443, among them https://www.cisa.gov, https://services.nvd.nist.gov, https://epss.empiricalsecurity.com, https://api.github.com, https://storage.googleapis.com, https://api.msrc.microsoft.com, https://security.access.redhat.com, https://endoflife.date and security news sites | No | Partial |
| [threat-connectors](#threat-connectors) | The REST, RSS or TAXII address you enter, HTTPS | No | Partial |
| [threat-alerts](#threat-alerts) | The chat webhook you enter, HTTPS; also e-mail, SMS and push as listed there | No | Partial |
| [crypto-standards](#crypto-standards) | https://csrc.nist.gov, https://www.nist.gov, https://www.bsi.bund.de, https://www.ncsc.gov.uk, TCP 443 | No | Partial |
| [ai-ticket-gateway](#ai-ticket-gateway) | https://api.anthropic.com or https://api.openai.com, TCP 443; or an approved Ollama address | No | Partial |
| [ai-installation-provider](#ai-installation-provider) | The provider you select: https://api.anthropic.com, https://api.openai.com, https://api.moonshot.cn, https://api.minimax.chat or https://api.minimax.io, TCP 443 | No | Partial |
| [ai-local-model](#ai-local-model) | The Ollama address you enter, default http://localhost:11434 | No | Partial |
| [ai-property-import](#ai-property-import) | The public page a user enters, HTTP or HTTPS; then https://api.anthropic.com, TCP 443 | No | Partial |
| [receipt-text-recognition](#receipt-text-recognition) | Google Cloud Vision, an address chosen by its library, TCP 443 | No | Partial |
| [credential-tests](#credential-tests) | The provider whose key is tested, HTTPS 443 | No | Partial |
| [local-services](#local-services) | The database (SQLite file, or MariaDB/MySQL on TCP 3306), Redis (TCP 6379) if configured, DNS (port 53) | Yes | Partial |

## Updates and installation

### update-check

| | |
|---|---|
| Destination | https://api.github.com and https://raw.githubusercontent.com, TCP 443 |
| Purpose | Finds newer releases of Clientst0r and their notes. Optional. |
| Started by | core/upgrade (scheduler task update_check) |
| When | Every 15 minutes, and when someone opens or refreshes Settings, Updates. |
| What is sent | A read request for the public release list. GitHub sees the server address, the time and a standard client name. If GITHUB_TOKEN is set in .env, that token is sent too. No installation id, version, customer or usage data. |
| How to turn it off | Turn off "System Update Check" under Settings, Scheduled Tasks, and do not open the Updates page. |
| Without it | No update notices. Everything else works. |
| Limits | Third party: retention and use by the recipient are not known to the project. The name lookup was observed on a throwaway installation; the content was read from the source, not captured. |
| On after installation | Yes |
| Source | [core/upgrade/discovery.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/upgrade/discovery.py#L56-L58), [core/upgrade/discovery.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/upgrade/discovery.py#L89-L94), [core/upgrade/channels.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/upgrade/channels.py#L86-L93), [core/models/scheduling.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/scheduling.py#L772) |

### update-apply

| | |
|---|---|
| Destination | https://github.com (git), https://pypi.org and https://files.pythonhosted.org (pip), https://raw.githubusercontent.com (fallback script), TCP 443 |
| Purpose | Downloads a release and its locked Python packages. Optional: needed to update online; not needed to run. |
| Started by | core/upgrade, deploy/update_instructions.sh, scripts/auto_update.sh, root helper |
| When | Someone presses Apply, or the daily clientst0r-auto-update timer where automatic updates were turned on. |
| What is sent | Requests for the public repository and for named packages and versions. The package index sees which locked packages are fetched. |
| How to turn it off | Leave automatic updates off and do not press Apply; or point git and pip at your own mirrors. |
| Without it | Updates cannot be downloaded. The running version keeps working. |
| Limits | Package index addresses are pip defaults and can be changed on the server. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/upgrade/revision.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/upgrade/revision.py#L155-L164), [core/upgrade/preflight.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/upgrade/preflight.py#L252-L303), [deploy/update_instructions.sh](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/deploy/update_instructions.sh#L231-L239), [scripts/auto_update.sh](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/scripts/auto_update.sh#L58) |

### install-dependencies

| | |
|---|---|
| Destination | Your Linux package mirrors (HTTP 80 or HTTPS 443); https://pypi.org, https://files.pythonhosted.org, https://registry.npmjs.org, https://github.com, container registries (docker.io, ghcr.io), TCP 443 |
| Purpose | Installs system packages, Python packages, container images and, when npm is present, the Snyk command-line tool. Optional: needed for an online installation. |
| Started by | install.sh, scripts/bootstrap_ubuntu.sh, Dockerfile, docker-compose.yml |
| When | Running the installer, building or pulling the container image. |
| What is sent | Requests for named packages and images. |
| How to turn it off | Install from your own mirrors or a prepared image. The installer has no switch to leave out the Snyk tool; it can be removed afterwards with npm uninstall -g snyk. |
| Without it | A new online installation cannot finish. |
| Limits | What the npm and Snyk installers contact beyond the registry was not reviewed. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | Yes |
| Source | [install.sh](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/install.sh#L66), [install.sh](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/install.sh#L630-L634), [install.sh](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/install.sh#L678-L704), [Dockerfile](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/Dockerfile#L46-L59) |

### mobile-build-tools

| | |
|---|---|
| Destination | https://deb.nodesource.com, https://registry.npmjs.org, https://expo.dev, TCP 443 |
| Purpose | Builds the mobile app on the server. Optional. |
| Started by | core/management/commands/build_mobile_app.py |
| When | An administrator starts a mobile build. The app source is not part of the public repository. |
| What is sent | Requests for packages; build tools may send their own usage data. |
| How to turn it off | Do not start a mobile build. |
| Without it | Mobile builds fail. |
| Limits | What the Expo build tools send was not reviewed. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/management/commands/build_mobile_app.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/management/commands/build_mobile_app.py) |

### server-package-check

| | |
|---|---|
| Destination | Your configured Linux package mirrors, HTTP 80 or HTTPS 443 |
| Purpose | Lists operating system packages with security updates and, on request, installs them. Optional. |
| Started by | core/management/commands/scan_system_packages.py and update_system_packages.py, Settings, Security |
| When | Daily once an administrator sets up the package scanner timer, or when someone starts a scan or an update. |
| What is sent | Requests to the mirrors your system already uses. |
| How to turn it off | Do not set up the timer (Settings, Security), or stop clientst0r-package-scanner.timer. |
| Without it | The last package list is used and may be old. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/management/commands/scan_system_packages.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/management/commands/scan_system_packages.py#L86-L135) |

## Security checks

### geoip-database

| | |
|---|---|
| Destination | https://download.db-ip.com, TCP 443 |
| Purpose | Downloads the monthly country database used for country firewall rules and the sign-in map. Optional. |
| Started by | core/geoip_db.py (scheduler task update_geoip_db) |
| When | The scheduler checks daily and downloads when the file is missing or older than 25 days. It runs on a fresh installation. |
| What is sent | A request for a public file. DB-IP sees the server address. |
| How to turn it off | Turn off "GeoIP Country Database Refresh" under Settings, Scheduled Tasks. |
| Without it | Countries are unknown or come from an old file. |
| Limits | Third party: retention and use by the recipient are not known to the project. The name lookup was observed on a throwaway installation; the content was read from the source, not captured. |
| On after installation | Yes |
| Source | [core/geoip_db.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/geoip_db.py#L34), [core/geoip_db.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/geoip_db.py#L115-L142), [core/models/scheduling.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/scheduling.py#L765) |

### geoip-online-lookup

| | |
|---|---|
| Destination | https://api.db-ip.com, TCP 443 |
| Purpose | Finds the country of a visitor when the local country database is missing. Optional. |
| Started by | core/geoip_db.py, core/firewall_middleware.py |
| When | A request arrives, the country firewall is on, no database file exists and the online lookup is on. Answers are kept for a day. |
| What is sent | The IP address of the visitor, encrypted in transit. |
| How to turn it off | Turn off "Look up countries online when the local database is missing" on the firewall page, or keep the local database in place: with it, no lookup is made. |
| Without it | The country is unknown for that visitor. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/geoip_db.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/geoip_db.py#L75-L112), [core/firewall_middleware.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/firewall_middleware.py#L32-L35), [core/firewall_middleware.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/firewall_middleware.py#L79) |

### breached-password-server

| | |
|---|---|
| Destination | https://api.pwnedpasswords.com, TCP 443 |
| Purpose | Checks whether vault passwords appear in known breaches. Optional. |
| Started by | vault/breach_checker.py (scheduler task password_breach_scan) |
| When | Once a day for the vault items the server can read, when someone saves a password or starts a check. |
| What is sent | The first 5 characters of the SHA-1 hash of each password. Not the password, its full hash, the title or the customer. If a Have I Been Pwned key is saved under Settings, Security, that key. |
| How to turn it off | Set HIBP_ENABLED=False in .env, which also stops the check on save, or turn off "Password Breach Scanning" under Settings, Scheduled Tasks. |
| Without it | Items are not checked; saving still works. |
| Limits | The switch does not cover the check in the browser, listed separately. Third party: Have I Been Pwned answers with every hash suffix for the prefix, so it is not told which one was meant. What it logs is not known to the project. The name lookup was observed on a throwaway installation; the content was read from the source, not captured. |
| On after installation | Yes |
| Source | [vault/breach_checker.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/vault/breach_checker.py#L17-L66), [core/models/scheduling.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/scheduling.py#L449) |

### breached-password-browser

| | |
|---|---|
| Destination | https://api.pwnedpasswords.com from the browser of the user, TCP 443 |
| Purpose | Warns while a password is typed or generated in the vault form. Optional. |
| Started by | templates/vault/password_form.html |
| When | A user enters a password in the vault item form. |
| What is sent | The first 5 characters of its SHA-1 hash. The service also sees the address of the user and the origin of your site. |
| How to turn it off | No setting. Remove the address from the connect-src rule of the content security policy or block it on your network. |
| Without it | No warning in the form. |
| Limits | Third party: as for the server check. Read from the source; not observed on the network. |
| On after installation | Yes |
| Source | [templates/vault/password_form.html](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/templates/vault/password_form.html#L639), [config/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/config/settings.py#L722) |

### python-package-audit

| | |
|---|---|
| Destination | https://pypi.org, TCP 443 |
| Purpose | Reports known vulnerabilities in the installed Python packages. Optional. |
| Started by | core/management/commands/scan_python_packages.py, child process pip-audit (scheduler task python_dep_scan) |
| When | Once a day, and when someone starts it. |
| What is sent | Names and versions of the installed Python packages. |
| How to turn it off | Turn off "Python Dependency Vulnerability Scan" under Settings, Scheduled Tasks. |
| Without it | The last result stays and shows its date. |
| Limits | The address is chosen by pip-audit, a separate program. Third party: retention and use by the recipient are not known to the project. The name lookup was observed on a throwaway installation; the content was read from the source, not captured. |
| On after installation | Yes |
| Source | [core/management/commands/scan_python_packages.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/management/commands/scan_python_packages.py#L64-L110), [core/models/scheduling.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/scheduling.py#L492) |

### snyk

| | |
|---|---|
| Destination | https://api.snyk.io and other Snyk addresses chosen by its tool; for a container scan the registry of the image an administrator entered; https://registry.npmjs.org for the version check, TCP 443 |
| Purpose | Scans dependencies, and if selected code, containers and configuration, of the Clientst0r installation. Optional. |
| Started by | core/snyk_cli.py, core/settings_views/snyk.py, core/management/commands/run_snyk_scan.py, child process snyk |
| When | After an administrator enters a Snyk token and turns it on: on request, and at the chosen frequency while automated security scans are switched on (off by default). |
| What is sent | The Snyk token and what the ticked scan types need: the dependency list, with Snyk Code the source code of the installation folder, and with a container scan what the tool reads from the image entered. The tool may send its own usage data. |
| How to turn it off | Settings, Snyk: turn it off. The automatic scans alone: Security Dashboard, or the frequency Manual Only. |
| Without it | No Snyk results. |
| Limits | The Snyk tool is separate software; what it sends was not captured, and the project does not switch off its usage reporting. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/management/commands/run_snyk_scan.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/management/commands/run_snyk_scan.py#L28-L43), [core/management/commands/run_snyk_scan.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/management/commands/run_snyk_scan.py#L152-L175), [core/snyk_cli.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/snyk_cli.py#L27), [core/settings_views/snyk.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/settings_views/snyk.py#L332), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L251), [core/snyk_schedule.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/snyk_schedule.py#L17-L54), [core/container_images.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/container_images.py) |

### audit-external-copy

| | |
|---|---|
| Destination | Your log server: syslog over TLS (default TCP 6514), HTTPS or Splunk HEC |
| Purpose | Keeps a second copy of the audit log outside the server. Optional. |
| Started by | audit/shipping.py |
| When | Continuously after an administrator adds a destination. |
| What is sent | Audit records: who did what and when, addresses, customer and object names. |
| How to turn it off | Remove the destination under Settings. |
| Without it | Records wait locally and are sent later. |
| Limits | None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [audit/shipping.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/audit/shipping.py#L77-L215) |

## Maps, addresses and buildings

### geocoding-openstreetmap

| | |
|---|---|
| Destination | https://nominatim.openstreetmap.org, TCP 443 |
| Purpose | Turns a site address into coordinates for the map. Optional. |
| Started by | locations/services/geocoding.py, accounts/views/organizations.py, locations/views.py |
| When | Someone saves a customer organization with an address, or saves a location with "auto geocode" ticked (it is ticked at first), or presses the geocode button. Used when no Google Maps key is stored. |
| What is sent | The full postal address of the site and a fixed client name. Not the customer name. |
| How to turn it off | Turn off the "Location maps" module: no address is looked up anywhere. For one location, untick "auto geocode". |
| Without it | The site has no coordinates; saving still works. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | Yes |
| Source | [locations/services/geocoding.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/services/geocoding.py#L23-L24), [locations/services/geocoding.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/services/geocoding.py#L126-L184), [accounts/views/organizations.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/accounts/views/organizations.py#L154-L167), [locations/forms.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/forms.py#L13-L17) |

### map-tiles

| | |
|---|---|
| Destination | https://*.tile.openstreetmap.org from the browser of the user, TCP 443 |
| Purpose | Draws the background of the client locations map. Optional. |
| Started by | static/js/dashboard_map.js (dashboard map widget) |
| When | A user opens a page with the map widget. |
| What is sent | Which map squares are shown, which can reveal the region of customer sites; the address of the user; the origin of your site. |
| How to turn it off | Remove the map widget, or turn off location maps under Settings, Modules. |
| Without it | Markers show on an empty background. |
| Limits | The content security policy also allows server.arcgisonline.com; no page of the reviewed version loads from it. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | Yes |
| Source | [static/js/dashboard_map.js](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/static/js/dashboard_map.js#L411), [config/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/config/settings.py#L678), [locations/dashboard_map.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/dashboard_map.py#L107) |

### google-maps

| | |
|---|---|
| Destination | https://maps.googleapis.com from the server; https://www.google.com/maps/embed from the browser, TCP 443 |
| Purpose | Geocoding, building pictures and an embedded map from Google. Optional. |
| Started by | locations/services/geocoding.py and satellite_imagery.py, templates/locations/location_detail.html |
| When | After an administrator stores a Google Maps key: saving a location, fetching a picture, opening a location page. |
| What is sent | Postal address or coordinates of the site and the key. The embedded map gives the browser the key and tells Google the address of the user. |
| How to turn it off | Remove the key under Settings, AI & LLM. Restrict the key to your site at Google. Or turn off the "Location maps" module. |
| Without it | OpenStreetMap is used for geocoding; no pictures. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [locations/services/geocoding.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/services/geocoding.py#L69-L123), [locations/services/satellite_imagery.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/services/satellite_imagery.py#L91-L121), [templates/locations/location_detail.html](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/templates/locations/location_detail.html#L456), [locations/views.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/views.py#L246) |

### satellite-images

| | |
|---|---|
| Destination | https://api.mapbox.com and https://dev.virtualearth.net, TCP 443 |
| Purpose | Building pictures from Mapbox or Bing. Optional. |
| Started by | locations/services/satellite_imagery.py |
| When | A location picture is fetched and a key for one of them is saved under Settings, AI & LLM, and no Google Maps key is. |
| What is sent | Coordinates of the site and the key. |
| How to turn it off | Clear the saved key under Settings, AI & LLM. Or turn off the "Location maps" module. |
| Without it | No picture. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [locations/services/satellite_imagery.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/services/satellite_imagery.py#L24-L42), [locations/services/satellite_imagery.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/services/satellite_imagery.py#L123-L186) |

### property-records

| | |
|---|---|
| Destination | https://app.regrid.com, https://api.gateway.attomdata.com, https://opendata.coj.net, TCP 443 |
| Purpose | Looks up building size and owner in property records. Optional. |
| Started by | locations/services/property_data.py and municipal_data.py |
| When | Someone saves a location with "fetch property data" ticked or presses the button. Regrid and ATTOM need a key; the city portal is asked only for Jacksonville, Florida. |
| What is sent | Postal address or coordinates of the site, and the key. |
| How to turn it off | Untick the option and remove the keys. Or turn off the "Location maps" module. |
| Without it | No building data. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | Depends |
| Source | [locations/services/property_data.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/services/property_data.py#L101-L194), [locations/services/municipal_data.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/services/municipal_data.py), [locations/forms.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/forms.py#L18-L22) |

### dispatch-routing

| | |
|---|---|
| Destination | The OSRM routing server you enter, HTTP or HTTPS |
| Purpose | Road travel times for dispatching. Optional. |
| Started by | field_ops/geo_dispatch.py |
| When | A dispatcher asks for travel times and routing is set to OSRM. |
| What is sent | Coordinates of the technician and of the site. |
| How to turn it off | Set routing to off (field operations settings). |
| Without it | Straight-line estimates are used. |
| Limits | A public server chosen here would receive technician positions. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [field_ops/geo_dispatch.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/field_ops/geo_dispatch.py#L210-L235) |

## Pages in the browser

### diagram-editor

| | |
|---|---|
| Destination | https://embed.diagrams.net from the browser of the user, TCP 443 |
| Purpose | The drawing editor for diagrams. Optional. |
| Started by | templates/docs/diagram_editor.html |
| When | A user opens a diagram for editing. |
| What is sent | The editor page loads from diagrams.net and handles the diagram inside the browser. The diagram is passed to that page with browser messaging. The address of the user and the origin of your site are visible to it. |
| How to turn it off | Turn off diagrams under Settings, Modules. |
| Without it | Diagrams cannot be edited; stored pictures still show. |
| Limits | The editor is code served by diagrams.net at the time of use, so what it does with the diagram cannot be fixed or verified here. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | Yes |
| Source | [templates/docs/diagram_editor.html](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/templates/docs/diagram_editor.html#L45), [templates/docs/diagram_editor.html](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/templates/docs/diagram_editor.html#L63), [config/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/config/settings.py#L726) |

### diagram-pictures

| | |
|---|---|
| Destination | https://exp.diagrams.net, TCP 443 |
| Purpose | Makes preview pictures of diagrams. Optional. |
| Started by | docs/management/commands/generate_diagram_pngs.py |
| When | An administrator runs the generate_diagram_pngs command. |
| What is sent | The complete diagram content. |
| How to turn it off | Do not run the command. |
| Without it | No new preview pictures. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [docs/management/commands/generate_diagram_pngs.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/management/commands/generate_diagram_pngs.py) |

### background-pictures

| | |
|---|---|
| Destination | https://images.unsplash.com and https://picsum.photos from the browser of the user, TCP 443 |
| Purpose | Page background pictures. Optional. |
| Started by | core/backgrounds.py |
| When | A user picks one of the preset or random backgrounds. New profiles have none. |
| What is sent | The address of the user and the origin of your site. |
| How to turn it off | Choose no background, a colour or an uploaded picture, or set one for everyone as administrator. |
| Without it | Plain background. |
| Limits | The default content security policy does not list these hosts, so a browser is expected to block them unless CSP_IMG_SRC_EXTRA adds them; this was not tried in a browser. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/backgrounds.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/backgrounds.py#L19-L30), [core/backgrounds.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/backgrounds.py#L58-L71), [config/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/config/settings.py#L721) |

### browser-extension

| | |
|---|---|
| Destination | The server address the user enters, HTTPS 443 |
| Purpose | Vault search and form filling. Optional. |
| Started by | clientst0r-extension |
| When | A user installs the extension and enters a server address and an API key. |
| What is sent | Search text, requests for items and the API key, to your own server. |
| How to turn it off | Remove the extension. |
| Without it | The extension does not work. |
| Limits | The extension asks the browser for access to all sites so that it can fill forms. None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [clientst0r-extension/manifest.json](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/clientst0r-extension/manifest.json), [clientst0r-extension/src/background/service-worker.js](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/clientst0r-extension/src/background/service-worker.js#L39-L95) |

### mobile-app

| | |
|---|---|
| Destination | The server address the user enters, HTTPS 443; the push service of Expo, https://exp.host, for a push address |
| Purpose | Field work, tickets and vault on a phone. Optional. |
| Started by | Clientst0r Mobile (source not in the public repository) |
| When | A user installs the app and signs in. |
| What is sent | To your server: sign-in, tickets, photos, time clock and, if allowed, location. To Expo: a request for a push address after the user allows notifications. |
| How to turn it off | Do not use the app; refuse notifications and location. |
| Without it | The app does not work without the server. |
| Limits | The app source was read on a development computer on 2026-12-29; it is not public, so readers cannot check this entry. The source has a crash reporting option (Sentry) that acts only when a build is made with an address for it and with its library, which is not in the dependency list of that source. The builds in the app store were not examined. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [docs/PRIVACY_POLICY.md](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/PRIVACY_POLICY.md), [api_mobile/views_notifications.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/api_mobile/views_notifications.py#L42-L83) |

## Messages and notifications

### mail-smtp

| | |
|---|---|
| Destination | Your mail server, SMTP (default TCP 587 with STARTTLS; TLS and other ports can be set) |
| Purpose | Sends notifications, ticket replies, invoices, reports and sign-in links. Optional. |
| Started by | core/mailer.py and every feature that sends e-mail |
| When | After an administrator turns on mail: whenever a message is due. |
| What is sent | Recipients, subject, text and attachments. Depending on the feature this includes customer names, ticket text and documents. |
| How to turn it off | Settings, SMTP: turn it off. |
| Without it | Messages are not sent; ticket mail is retried. |
| Limits | Third party: your mail provider, under your contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/mailer.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/mailer.py#L20-L47), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L173) |

### mail-imap

| | |
|---|---|
| Destination | The mailbox server you enter, IMAP over TLS (default TCP 993) |
| Purpose | Turns incoming mail into tickets. Optional. |
| Started by | psa/imap_guard.py (scheduler task psa_poll_email) |
| When | Every 5 minutes for each configured mailbox. |
| What is sent | Mailbox sign-in; reads and marks messages. |
| How to turn it off | Turn off or remove the mailbox. |
| Without it | No tickets from mail until it is back. |
| Limits | Third party: your mail provider, under your contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [psa/imap_guard.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/psa/imap_guard.py#L22-L52) |

### mail-microsoft-graph

| | |
|---|---|
| Destination | https://graph.microsoft.com and https://login.microsoftonline.com, TCP 443 |
| Purpose | Reads a ticket mailbox and sends ticket mail through Microsoft 365. Optional. |
| Started by | psa/graph_outbound.py, integrations/providers/m365.py |
| When | Every 5 minutes for each configured mailbox, and when ticket mail is sent. |
| What is sent | Application credential; message content, recipients and attachments. |
| How to turn it off | Remove the mailbox or the connection. |
| Without it | Mail is retried later. |
| Limits | Third party: Microsoft, under your tenant contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [psa/graph_outbound.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/psa/graph_outbound.py#L82-L125), [integrations/providers/m365.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/m365.py#L584-L692) |

### mobile-push

| | |
|---|---|
| Destination | https://exp.host/--/api/v2/push/send, TCP 443; Expo passes it on to Google or Apple |
| Purpose | Notifications in the mobile app. Optional. |
| Started by | api_mobile/push.py |
| When | A ticket is assigned or another notification is due for a user whose app registered for push. |
| What is sent | The push address of the device, a title (up to 120 characters), a text (up to 240 characters, which can include the ticket subject and the start of a public comment, not the text of an internal note) and a link inside the app. |
| How to turn it off | Sign out of the app or refuse notifications on the phone. There is no server switch. |
| Without it | No push; the notification still shows in the application. |
| Limits | The text is readable by Expo and by the Google or Apple push service. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [api_mobile/push.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/api_mobile/push.py#L33-L64), [api_mobile/push.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/api_mobile/push.py#L77-L120), [api_mobile/signals.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/api_mobile/signals.py#L44) |

### web-push

| | |
|---|---|
| Destination | https://fcm.googleapis.com, https://*.push.services.mozilla.com, https://*.push.apple.com, https://*.notify.windows.com, TCP 443 |
| Purpose | Notifications in the browser. Optional. |
| Started by | psa/webpush.py |
| When | A notification is due for a user who allowed browser notifications. |
| What is sent | The subscription address and an encrypted message. |
| How to turn it off | Turn notifications off in the browser or in the profile. |
| Without it | No push; the notification still shows in the application. |
| Limits | Third party: the push service cannot read the text, which is encrypted for the browser; it sees time, size and subscription. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [psa/webpush.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/psa/webpush.py#L54-L60), [psa/webpush.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/psa/webpush.py#L182-L230) |

### sms

| | |
|---|---|
| Destination | https://api.twilio.com, https://api.plivo.com, https://rest.nexmo.com, https://api.telnyx.com, TCP 443 |
| Purpose | Text messages. Optional. |
| Started by | core/sms.py, core/services/api_key_validator.py |
| When | After an administrator turns on SMS and installs the library of the provider: alerts and messages that use SMS. |
| What is sent | Phone number, text and account credential. |
| How to turn it off | Settings, SMS: turn it off. |
| Without it | No text messages. |
| Limits | The provider libraries are not in the locked requirements, and they choose the exact address. Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/sms.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/sms.py#L12-L190), [core/services/api_key_validator.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/services/api_key_validator.py#L116-L190), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L317) |

### telephony

| | |
|---|---|
| Destination | https://api.twilio.com, TCP 443 |
| Purpose | Click to call. Optional. |
| Started by | telephony/adapters/twilio.py |
| When | A technician presses call, after an administrator turned telephony and click to call on. |
| What is sent | Phone numbers of the technician and the customer, the caller number, a callback address and the account credential. |
| How to turn it off | Turn telephony or the connection off. |
| Without it | No click to call. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [telephony/adapters/twilio.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/telephony/adapters/twilio.py#L54), [telephony/adapters/twilio.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/telephony/adapters/twilio.py#L196-L240) |

### webhooks

| | |
|---|---|
| Destination | The address you enter, HTTP or HTTPS |
| Purpose | Tells another system about events. Optional. |
| Started by | core/webhook_sender.py, core/webhook_outbox.py |
| When | An event a customer webhook is subscribed to. |
| What is sent | The event, with record names and ids, signed when a secret is set. |
| How to turn it off | Remove the webhook, or turn webhooks off under Settings, Modules. |
| Without it | Deliveries are retried, then marked as failed. |
| Limits | Third party: the recipient you choose. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/webhook_sender.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/webhook_sender.py#L67-L175), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L329) |

### partner-ticket-share

| | |
|---|---|
| Destination | The address of a partner you enter, HTTPS |
| Purpose | Hands a ticket to an outsourcing partner. Optional. |
| Started by | psa/views/outsourcing.py |
| When | Someone shares a ticket with a partner. |
| What is sent | Ticket details, signed. |
| How to turn it off | Remove the partner address. |
| Without it | Sharing fails with a message. |
| Limits | Third party: the partner you choose. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [psa/views/outsourcing.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/psa/views/outsourcing.py#L40-L85) |

### bug-report

| | |
|---|---|
| Destination | https://api.github.com from the server, or https://github.com in the browser, TCP 443 |
| Purpose | Reports a problem to the project as a public GitHub issue. Optional. |
| Started by | core/views/operations.py, core/github_api.py |
| When | A user fills in the report form. With a stored GitHub token the server creates the issue; without one the browser opens a prepared GitHub page that the user can still change. |
| What is sent | Title, description, versions, browser and system details, and the name, e-mail address and organization of the reporter. Known secret patterns are removed first. GitHub issues are public. |
| How to turn it off | Do not use the form. |
| Without it | The report cannot be sent. |
| Limits | Only patterns that look like secrets are removed; the text is otherwise sent as written. Third party: GitHub publishes issues to everyone. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/views/operations.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/views/operations.py#L202-L305), [core/github_api.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/github_api.py#L53-L110), [core/github_api.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/github_api.py#L192-L268) |

## Monitoring

### website-monitoring

| | |
|---|---|
| Destination | The sites you add, HTTP or HTTPS |
| Purpose | Checks whether a site answers and when its certificate ends. Optional. |
| Started by | monitoring/models.py (scheduler task website_monitoring) |
| When | Every 5 minutes for the sites that are due. Nothing until a site is added. |
| What is sent | A normal page request. |
| How to turn it off | Remove the site or turn monitoring off under Settings, Modules. |
| Without it | Sites show as down. |
| Limits | Third party: the monitored site. The name lookup was observed on a throwaway installation; the content was read from the source, not captured. |
| On after installation | No |
| Source | [monitoring/models.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/monitoring/models.py#L121-L247) |

### wan-ping

| | |
|---|---|
| Destination | The WAN addresses you add, ICMP |
| Purpose | Checks internet lines of customer sites. Optional. |
| Started by | locations/wan_checks.py, child process ping (scheduler task check_wans) |
| When | Every minute for the lines that are due. Nothing until a line with monitoring is added. |
| What is sent | Ping packets. |
| How to turn it off | Turn monitoring off for the line. |
| Without it | Lines show as down. |
| Limits | Third party: the owner of the address. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [locations/wan_checks.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/wan_checks.py#L60-L110) |

### domain-discovery

| | |
|---|---|
| Destination | DNS servers of the system (port 53); https://data.iana.org; the registry server it names; https://mta-sts.<domain>; the domain itself on TCP 443 |
| Purpose | Reads public DNS, registration and certificate data of customer domains. Optional. |
| Started by | customer360/domain_discovery.py (scheduler task customer360_domain_discovery) |
| When | Hourly, for domains whose scheduled discovery someone turned on and that were not checked in the last day; or when someone starts a check. Scheduled discovery is off for a new domain. |
| What is sent | The domain name. |
| How to turn it off | Turn discovery off on the domain, or turn off "Customer Domain Discovery and Findings" under Settings, Scheduled Tasks. |
| Without it | The last results stay with their date. |
| Limits | Third party: DNS and registry operators see the query. The name lookup was observed on a throwaway installation; the content was read from the source, not captured. |
| On after installation | No |
| Source | [customer360/domain_discovery.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/customer360/domain_discovery.py#L51), [customer360/domain_discovery.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/customer360/domain_discovery.py#L323-L350), [customer360/domain_discovery.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/customer360/domain_discovery.py#L385-L530), [core/models/scheduling.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/scheduling.py#L1063) |

### kb-link-check

| | |
|---|---|
| Destination | Sites linked from published articles, HTTP or HTTPS |
| Purpose | Finds dead links. Optional. |
| Started by | docs/services/link_check.py (scheduler task kb_link_check) |
| When | Daily, at most 200 addresses in a run and each at most once a week. |
| What is sent | A HEAD request for the linked address, so a private share link inside a published article is requested too. |
| How to turn it off | Turn off "KB Dead Link Check" under Settings, Scheduled Tasks. |
| Without it | Links are not checked. |
| Limits | Third party: the linked sites. The name lookup was observed on a throwaway installation; the content was read from the source, not captured. |
| On after installation | Yes |
| Source | [docs/services/link_check.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/services/link_check.py#L37), [docs/services/link_check.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/services/link_check.py#L163-L200), [core/models/scheduling.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/scheduling.py#L841) |

### network-config-backup

| | |
|---|---|
| Destination | Network devices you add, SSH (default TCP 22) |
| Purpose | Saves switch, router and firewall configurations. Optional. |
| Started by | netconfig/adapters.py and hostkeys.py (scheduler task network_config_backup) |
| When | On the schedule of each device. Nothing until a device is added. |
| What is sent | Sign-in with a vault credential and read commands. The host key is pinned. |
| How to turn it off | Turn the device off. |
| Without it | No new copies. |
| Limits | None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [netconfig/adapters.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/netconfig/adapters.py), [netconfig/hostkeys.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/netconfig/hostkeys.py) |

### site-collector

| | |
|---|---|
| Destination | Your Clientst0r server, HTTPS 443; devices on the site network (ping, name lookup) |
| Purpose | Reports devices found at a customer site. Optional. |
| Started by | deploy/network-collector/collector.py |
| When | Someone installs and starts the collector at the site. |
| What is sent | Names, addresses and types of devices, with a collector token, to your server. |
| How to turn it off | Stop the collector. |
| Without it | Nothing is reported. |
| Limits | None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [deploy/network-collector/collector.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/deploy/network-collector/collector.py) |

## Hardware and catalogue data

### firmware-check

| | |
|---|---|
| Destination | https://fw-update.ubnt.com, TCP 443 |
| Purpose | Finds newer Ubiquiti firmware. Optional. |
| Started by | assets/health.py (scheduler task firmware_check) |
| When | Daily after firmware checks are turned on. |
| What is sent | A request for the public firmware list. |
| How to turn it off | Settings: leave firmware checks off. |
| Without it | No firmware notices. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [assets/health.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/assets/health.py#L142-L158), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L589) |

### warranty-lookup

| | |
|---|---|
| Destination | https://apigtwb2c.us.dell.com, https://warranty.api.hp.com, https://supportapi.lenovo.com, TCP 443 |
| Purpose | Looks up warranty dates. Optional. |
| Started by | integrations/providers/warranty (scheduler task warranty_check) |
| When | Daily after warranty checks are turned on and a connection is added, or on request. |
| What is sent | Serial number and the vendor credential. |
| How to turn it off | Leave warranty checks off or remove the connection. |
| Without it | Dates are entered by hand. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/warranty/dell.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/warranty/dell.py#L43-L60), [integrations/providers/warranty/hp.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/warranty/hp.py#L17-L45), [integrations/providers/warranty/lenovo.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/warranty/lenovo.py#L14-L40), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L590) |

### hardware-catalogue

| | |
|---|---|
| Destination | https://github.com/netbox-community/devicetype-library, TCP 443 |
| Purpose | Imports the public device catalogue. Optional. |
| Started by | hardware/catalog_import.py |
| When | An administrator starts the import. |
| What is sent | A request for a public repository. |
| How to turn it off | Do not start the import. |
| Without it | The built-in models are used. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [hardware/catalog_import.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/hardware/catalog_import.py#L54), [hardware/catalog_import.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/hardware/catalog_import.py#L100-L120) |

### article-library

| | |
|---|---|
| Destination | https://raw.githubusercontent.com, TCP 443 |
| Purpose | Imports sample articles. Optional. |
| Started by | docs/management/commands/fetch_kb_from_github.py |
| When | An administrator runs the command. |
| What is sent | A request for public files. |
| How to turn it off | Do not run the command. |
| Without it | No sample articles from there. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [docs/management/commands/fetch_kb_from_github.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/management/commands/fetch_kb_from_github.py) |

## Sign-in

### sso-ldap

| | |
|---|---|
| Destination | Your directory server, LDAPS 636 or LDAP 389 with StartTLS |
| Purpose | Sign-in and group membership from a directory. Optional. |
| Started by | accounts/ldap_backend.py, accounts/ldap_group_sync.py |
| When | After an administrator turns it on: at sign-in and every 15 minutes for groups. |
| What is sent | User name and password of the person signing in, the service account, group queries. |
| How to turn it off | Settings, Directory: turn it off. |
| Without it | Directory users cannot sign in; local accounts can. |
| Limits | StartTLS is on by default but can be turned off. None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [accounts/ldap_backend.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/accounts/ldap_backend.py#L68-L195), [accounts/ldap_group_sync.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/accounts/ldap_group_sync.py), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L193-L203) |

### sso-entra

| | |
|---|---|
| Destination | https://login.microsoftonline.com, https://graph.microsoft.com, TCP 443 |
| Purpose | Sign-in with Microsoft Entra ID. Optional. |
| Started by | accounts/azure_auth.py |
| When | After an administrator turns it on: at sign-in. |
| What is sent | The sign-in code and the application credential; reads the basic profile (User.Read, email). |
| How to turn it off | Settings, Directory: turn it off. |
| Without it | Microsoft users cannot sign in; local accounts can. |
| Limits | Third party: Microsoft, under your tenant contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [accounts/azure_auth.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/accounts/azure_auth.py#L50-L53), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L233) |

### sso-openid

| | |
|---|---|
| Destination | The identity provider you enter, HTTPS 443 |
| Purpose | Sign-in with an OpenID Connect provider. Optional. |
| Started by | oidc_sso/http.py, discovery.py, tokens.py |
| When | After an administrator adds a provider: at sign-in. |
| What is sent | The sign-in code and the client credential; reads the claims you map. |
| How to turn it off | Remove or turn off the provider. |
| Without it | Users of the provider cannot sign in; local accounts can. |
| Limits | Third party: the provider you choose. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [oidc_sso/http.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/oidc_sso/http.py#L36-L118) |

## Connected systems

### psa-sync

| | |
|---|---|
| Destination | The address of your PSA: Autotask, ConnectWise Manage, HaloPSA, Kaseya BMS, Syncro, Freshservice, Zendesk, ITFlow, RangerMSP, Alga PSA; HTTPS 443 |
| Purpose | Copies companies, contacts and tickets. Optional. |
| Started by | integrations/providers (scheduler task psa_sync, clientst0r-psa-sync.timer) |
| When | Hourly or on request, for each connection someone adds. |
| What is sent | The credential and read queries; ticket notes and new tickets where the provider supports writing and someone uses it. |
| How to turn it off | Turn off or delete the connection. |
| Without it | The last data stays with its sync time. |
| Limits | Third party: the vendor, under your contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/__init__.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/__init__.py#L17-L34), [integrations/providers/base.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/base.py#L123-L240), [integrations/provider_catalog.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/provider_catalog.py#L311-L496) |

### rmm-sync

| | |
|---|---|
| Destination | The address of your RMM: Atera, ConnectWise Automate and RMM, Datto, N-able N-central and N-sight, Kaseya VSA, MeshCentral (WebSocket), NinjaOne, Pulseway, Syncro, Tactical RMM; HTTPS 443 |
| Purpose | Copies devices, alerts and software. Optional. |
| Started by | integrations/providers/rmm (scheduler task rmm_sync, clientst0r-rmm-sync.timer) |
| When | Hourly or on request, for each connection someone adds. |
| What is sent | The credential and read queries. |
| How to turn it off | Turn off or delete the connection. |
| Without it | The last data stays with its sync time. |
| Limits | N-able N-sight takes its key in the query string, as its vendor requires. Third party: the vendor, under your contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/rmm_base.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/rmm_base.py), [integrations/provider_catalog.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/provider_catalog.py#L498-L760) |

### rem0te

| | |
|---|---|
| Destination | The address of your Rem0te server, HTTPS |
| Purpose | Remote sessions, device data and requests for a ticket. Optional. |
| Started by | integrations/rem0te, psa_ai/services/processor.py |
| When | After pairing: on schedule and when a technician asks for something. |
| What is sent | Signed requests with ticket number, device and technician; evidence for an analysis request. |
| How to turn it off | Turn off or remove the connection. |
| Without it | Local work continues; remote requests fail with a message. |
| Limits | None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/rem0te/client.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/rem0te/client.py#L70-L200), [psa_ai/services/processor.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/psa_ai/services/processor.py#L65-L215) |

### agit8or-connect

| | |
|---|---|
| Destination | The approved address of a paired application, HTTPS (443, or another port two administrators approved) |
| Purpose | Exchanges signed events and chosen customer lists with other applications. Optional. |
| Started by | agit8or_connect, connect |
| When | After Connect is turned on and an application is paired. |
| What is sent | What the granted scopes allow: status, events, customers that were offered. |
| How to turn it off | Settings, Integrations, Agit8or Connect: turn it off. |
| Without it | Events wait up to 7 days. |
| Limits | Third party: the application you pair. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [connect/transport.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/connect/transport.py#L31-L91), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L385), [docs/CONNECTED_APPLICATIONS.md](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/CONNECTED_APPLICATIONS.md#L52-L66) |

### microsoft365-tenant

| | |
|---|---|
| Destination | https://graph.microsoft.com, https://login.microsoftonline.com, TCP 443 |
| Purpose | Reads users, licences, sign-in protection and security state of a tenant. Optional. |
| Started by | integrations/providers/m365.py, integrations/m365_tenant |
| When | On schedule or on request, for each tenant connection someone adds. |
| What is sent | The application credential and read queries. |
| How to turn it off | Delete the connection and remove the application in the tenant. |
| Without it | The last data stays with its date. |
| Limits | Third party: Microsoft, under the tenant contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/m365.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/m365.py#L19-L85), [integrations/m365_tenant/fetch.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/m365_tenant/fetch.py#L23-L34) |

### microsoft365-administration

| | |
|---|---|
| Destination | https://graph.microsoft.com, https://login.microsoftonline.com, TCP 443 |
| Purpose | Carries out approved user and device changes in a tenant. Optional. |
| Started by | integrations/providers/m365_admin.py |
| When | An approved request, after a separate administrative application was added and turned on. |
| What is sent | The separate application credential; the user or device and the change. |
| How to turn it off | Turn administration off on the connection and remove that application in the tenant. |
| Without it | Changes are made in the Microsoft portal instead. |
| Limits | Third party: Microsoft, under the tenant contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/m365_admin.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/m365_admin.py#L30-L182) |

### microsoft365-documents

| | |
|---|---|
| Destination | https://graph.microsoft.com, https://login.microsoftonline.com and the SharePoint and OneDrive addresses of the tenant, TCP 443 |
| Purpose | Opens and edits documents stored in Microsoft 365. Optional. |
| Started by | integrations/m365docs |
| When | A user who connected an account opens a document. |
| What is sent | The access of the user; document content in both directions. |
| How to turn it off | Disconnect the account, or remove the connection. |
| Without it | Those documents cannot be opened. |
| Limits | Third party: Microsoft, under the tenant contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/m365docs/http.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/m365docs/http.py), [integrations/m365docs/scopes.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/m365docs/scopes.py#L20-L65) |

### office-editor

| | |
|---|---|
| Destination | The ONLYOFFICE or Collabora server you set up, HTTPS; the managed installation also uses docker.io, https://www.collaboraoffice.com and package mirrors |
| Purpose | Edits office documents in the browser. Optional. |
| Started by | office/net.py, office/providers |
| When | A user opens a document; an administrator installs the managed editor. |
| What is sent | Document content, a short-lived token and the name of the user, to the editor server. |
| How to turn it off | Turn the editor off under Settings. |
| Without it | Documents can be downloaded and uploaded instead. |
| Limits | None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [office/net.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/office/net.py#L97-L202), [deploy/office-helper/clientst0r-office-helper](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/deploy/office-helper/clientst0r-office-helper), [office/install_guidance.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/office/install_guidance.py) |

### network-controllers

| | |
|---|---|
| Destination | https://api.ui.com or your UniFi controller, your Omada controller, https://*.gwn.cloud; HTTPS |
| Purpose | Reads network devices. Optional. |
| Started by | integrations/providers/unifi.py, omada.py, grandstream.py (scheduler task sync_network_assets) |
| When | Every 30 minutes for each connection someone adds. |
| What is sent | The credential and read queries. |
| How to turn it off | Delete the connection. |
| Without it | The last data stays with its date. |
| Limits | Certificate checking can be turned off for a local controller. Third party: the vendor, when its cloud is used. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/unifi.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/unifi.py), [integrations/providers/omada.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/omada.py), [integrations/providers/grandstream.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/grandstream.py) |

### mdm

| | |
|---|---|
| Destination | https://graph.microsoft.com (Intune), your Jamf address, your Kandji address, https://api-business.apple.com, https://androidmanagement.googleapis.com, https://oauth2.googleapis.com; TCP 443 |
| Purpose | Reads managed devices; sends approved device actions where a separate action credential is set. Optional. |
| Started by | mdm/providers (scheduler task mdm_sync) |
| When | Hourly for each connection someone adds. |
| What is sent | The credential, read queries and approved actions. |
| How to turn it off | Delete the connection. |
| Without it | The last data stays with its date. |
| Limits | Third party: the vendor, under your contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [mdm/providers/base.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/mdm/providers/base.py), [mdm/providers/intune.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/mdm/providers/intune.py), [mdm/providers/jamf.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/mdm/providers/jamf.py), [mdm/providers/kandji.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/mdm/providers/kandji.py), [mdm/providers/abm.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/mdm/providers/abm.py), [mdm/providers/android.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/mdm/providers/android.py) |

### backup-monitoring

| | |
|---|---|
| Destination | The address of your Veeam, Proxmox Backup Server or Comet server, HTTPS |
| Purpose | Reads the results of customer backups. Optional. |
| Started by | backup_monitoring/providers (scheduler task poll_backup_monitoring) |
| When | Every 15 minutes for each connection someone adds. |
| What is sent | The credential and read queries. |
| How to turn it off | Delete the connection. |
| Without it | Results show as out of date. |
| Limits | None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [backup_monitoring/providers/_http.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/backup_monitoring/providers/_http.py), [backup_monitoring/providers/veeam.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/backup_monitoring/providers/veeam.py), [backup_monitoring/providers/pbs.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/backup_monitoring/providers/pbs.py), [backup_monitoring/providers/comet.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/backup_monitoring/providers/comet.py) |

### defender-alerts

| | |
|---|---|
| Destination | https://api.security.microsoft.com, https://login.microsoftonline.com, TCP 443 |
| Purpose | Reads Microsoft Defender alerts; sends approved isolation requests. Optional. |
| Started by | security_alerts/adapters/defender.py, security_alerts/isolation.py (scheduler task poll_security_alerts) |
| When | Every 5 minutes for each connection someone adds. |
| What is sent | The application credential, read queries, and the device and comment of an approved request. |
| How to turn it off | Delete the connection. |
| Without it | No new alerts. |
| Limits | Third party: Microsoft, under the tenant contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [security_alerts/adapters/defender.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/security_alerts/adapters/defender.py#L40-L190), [security_alerts/isolation.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/security_alerts/isolation.py#L174-L200) |

### google-licences

| | |
|---|---|
| Destination | https://licensing.googleapis.com, https://oauth2.googleapis.com, TCP 443 |
| Purpose | Reads Google Workspace licence assignments. Optional. |
| Started by | licensing/google_workspace.py (scheduler task sync_licenses) |
| When | Daily for each connection someone adds. |
| What is sent | A signed request of the service account and read queries. |
| How to turn it off | Delete the connection. |
| Without it | The last data stays with its date. |
| Limits | Third party: Google, under the customer contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [licensing/google_workspace.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/licensing/google_workspace.py#L24-L60) |

### data-imports

| | |
|---|---|
| Destination | https://api.itglue.com, your Hudu and ITFlow addresses, https://app.atera.com, Autotask, ConnectWise, Halo, SuperOps and Syncro addresses, HTTPS 443 |
| Purpose | Moves data from another product into Clientst0r. Optional. |
| Started by | imports/services, imports/migration |
| When | Someone starts an import or a rehearsal. |
| What is sent | The credential and read queries. |
| How to turn it off | Do not start an import; delete the stored source. |
| Without it | The import stops and can be repeated. |
| Limits | Third party: the vendor you leave or keep. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [imports/services/base.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/imports/services/base.py), [imports/migration/transport.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/imports/migration/transport.py), [imports/migration/sources.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/imports/migration/sources.py) |

### offhost-backup

| | |
|---|---|
| Destination | Your backup server, SFTP (default TCP 22), or a mounted folder |
| Purpose | Keeps encrypted backups on another machine. Optional. |
| Started by | core/offhost_backup/destinations.py (scheduler task offhost_backup) |
| When | On the schedule an administrator sets. |
| What is sent | Backup archives, encrypted on this server before they are sent. |
| How to turn it off | Turn it off under Settings. |
| Without it | Backups stay on this server only. |
| Limits | None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/offhost_backup/destinations.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/offhost_backup/destinations.py#L47-L240), [core/offhost_backup/archive.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/offhost_backup/archive.py) |

## Money and purchasing

### accounting

| | |
|---|---|
| Destination | https://quickbooks.api.intuit.com, https://oauth.platform.intuit.com, https://api.xero.com, https://identity.xero.com, TCP 443 |
| Purpose | Sends invoices and customers to the accounting system and reads payments. Optional. |
| Started by | integrations/providers/accounting (scheduler task accounting_sync, clientst0r-accounting-sync.timer) |
| When | After a connection is added and synchronisation is turned on, hourly or on request. |
| What is sent | Customer names and billing details, invoice lines and amounts; the access token. |
| How to turn it off | Turn off or delete the connection, and disconnect the application at the vendor. |
| Without it | Documents wait in the queue. |
| Limits | Third party: the vendor, under your contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/accounting/quickbooks_online.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/accounting/quickbooks_online.py#L46-L125), [integrations/providers/accounting/xero.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/accounting/xero.py#L40-L135) |

### payments

| | |
|---|---|
| Destination | https://api.stripe.com, https://api.gocardless.com, https://api-sandbox.gocardless.com, TCP 443 |
| Purpose | Takes card and direct debit payments and refunds. Optional. |
| Started by | integrations/providers/payment, payments/services.py |
| When | After a connection is added: a customer pays, an automatic payment is due, or someone refunds. |
| What is sent | Customer name and e-mail address, amount, currency, reference; the account key. Card numbers are entered on the page of the provider, not here. |
| How to turn it off | Delete the connection. |
| Without it | Payments cannot be started. |
| Limits | Third party: the payment provider, under your contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/payment/stripe.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/payment/stripe.py#L106-L200), [integrations/providers/payment/gocardless.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/payment/gocardless.py#L26-L130) |

### tax-rates

| | |
|---|---|
| Destination | https://rest.avatax.com, https://sandbox-rest.avatax.com, https://api.taxjar.com, https://api.sandbox.taxjar.com, TCP 443 |
| Purpose | Calculates sales tax. Optional. |
| Started by | integrations/providers/tax |
| When | After a connection is added: a taxed document is calculated. |
| What is sent | Addresses, amounts and tax codes of the document lines; the credential. |
| How to turn it off | Delete the connection. |
| Without it | The tax rates entered here are used. |
| Limits | What happens to a document when the service is down was not tested in this review. Third party: the tax service, under your contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/tax/avalara.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/tax/avalara.py#L35), [integrations/providers/tax/taxjar.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/tax/taxjar.py), [integrations/providers/tax/base.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/tax/base.py) |

### distributors

| | |
|---|---|
| Destination | https://api.pax8.com, https://api.ingrammicro.com, https://apis.tdsynnex.com, TCP 443 |
| Purpose | Prices, stock, orders and subscriptions. Optional. |
| Started by | integrations/providers/distributors (scheduler task sync_distributors) |
| When | After a connection is added: a check every hour, and when someone looks up a price or places an order. |
| What is sent | Search terms and order details; the credential. |
| How to turn it off | Delete the connection. |
| Without it | Prices and orders are not available. |
| Limits | Third party: the distributor, under your contract. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [integrations/providers/distributors/pax8.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/distributors/pax8.py), [integrations/providers/distributors/ingram_xvantage.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/distributors/ingram_xvantage.py#L44), [integrations/providers/distributors/synnex.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/integrations/providers/distributors/synnex.py#L40) |

## Threat information (module off by default)

### threat-feeds

| | |
|---|---|
| Destination | Public sources over HTTPS 443, among them https://www.cisa.gov, https://services.nvd.nist.gov, https://epss.empiricalsecurity.com, https://api.github.com, https://storage.googleapis.com, https://api.msrc.microsoft.com, https://security.access.redhat.com, https://endoflife.date and security news sites |
| Purpose | Downloads vulnerability lists, advisories and news. Optional. |
| Started by | threat_exposure/sources/builtin.py and http.py |
| When | After the module and the single source are turned on: on the schedule of each source. |
| What is sent | A request for public data with the client name Clientst0r and its version; an API key where one is entered. Matching with your devices is done on your server; no device or package list is sent. |
| How to turn it off | Turn off the source or the module. |
| Without it | The last data stays with its date. |
| Limits | The complete list of addresses is in threat_exposure/sources/builtin.py and in the allow-list of the drift check. Third party: public sources see the server address and the software version in the client name. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [threat_exposure/sources/builtin.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/threat_exposure/sources/builtin.py#L148-L190), [threat_exposure/http.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/threat_exposure/http.py#L15-L80), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L376) |

### threat-connectors

| | |
|---|---|
| Destination | The REST, RSS or TAXII address you enter, HTTPS |
| Purpose | Reads your own threat sources. Optional. |
| Started by | threat_exposure/connectors |
| When | After someone adds a connector: on its schedule. |
| What is sent | The credential you enter and read queries. |
| How to turn it off | Turn off or delete the connector. |
| Without it | The last data stays with its date. |
| Limits | Third party: the source you choose. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [threat_exposure/connectors/rest.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/threat_exposure/connectors/rest.py), [threat_exposure/connectors/rss_pull.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/threat_exposure/connectors/rss_pull.py) |

### threat-alerts

| | |
|---|---|
| Destination | The chat webhook you enter, HTTPS; also e-mail, SMS and push as listed there |
| Purpose | Sends threat alerts. Optional. |
| Started by | threat_exposure/workflows/channels.py |
| When | An alert rule someone added matches. |
| What is sent | Title, short text and a link of the alert. |
| How to turn it off | Turn off the rule. |
| Without it | Alerts show in the application only. |
| Limits | Third party: the chat service you choose. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [threat_exposure/workflows/channels.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/threat_exposure/workflows/channels.py#L1-L165) |

## Cryptographic Security (module off by default)

### crypto-standards

| | |
|---|---|
| Destination | https://csrc.nist.gov, https://www.nist.gov, https://www.bsi.bund.de, https://www.ncsc.gov.uk, TCP 443 |
| Purpose | Notices when an official page behind a policy has changed. Optional. |
| Started by | crypto_security/sources.py |
| When | After the module and "Standards updates" are turned on: once a week per page, a few pages at a time. |
| What is sent | A request for a public page. No data about the installation, its customers or devices is added. |
| How to turn it off | Turn off "Standards updates" in the settings of the module, or the module. |
| Without it | No notice of changed pages; the policies that came with the release still apply. |
| Limits | Only addresses that came with the release are read; a change never alters a rule by itself. Third party: the sites see the server address. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [crypto_security/sources.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/crypto_security/sources.py#L24), [crypto_security/sources.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/crypto_security/sources.py#L66-L69), [crypto_security/sources.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/crypto_security/sources.py#L93-L102) |

## AI (optional, off by default)

### ai-ticket-gateway

| | |
|---|---|
| Destination | https://api.anthropic.com or https://api.openai.com, TCP 443; or an approved Ollama address |
| Purpose | OPTIONAL AI for tickets: drafts, summaries, triage, troubleshooting. Optional. |
| Started by | psa_ai/services/gateway.py |
| When | Only when AI is on, a provider profile exists and the customer has an AI policy that allows it: a technician uses a feature, or an automatic feature that an administrator turned on runs. |
| What is sent | The parts of the ticket the policy allows, after credential patterns are removed. See AI data flows. |
| How to turn it off | Settings, AI: turn it off; or exclude the customer. |
| Without it | AI features say they are unavailable; tickets work as before. |
| Limits | Third party: the AI provider, under your contract with it. Its retention is not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [psa_ai/services/gateway.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/psa_ai/services/gateway.py#L59), [psa_ai/services/gateway.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/psa_ai/services/gateway.py#L235-L310), [core/ai_gate.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/ai_gate.py#L29-L57), [core/models/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/models/settings.py#L575) |

### ai-installation-provider

| | |
|---|---|
| Destination | The provider you select: https://api.anthropic.com, https://api.openai.com, https://api.moonshot.cn, https://api.minimax.chat or https://api.minimax.io, TCP 443 |
| Purpose | OPTIONAL AI for documentation, import review, asset notes, floor plans and receipts. Optional. |
| Started by | docs/services/llm_providers.py, docs/services/ai_guard.py |
| When | Only when AI is on and a provider key is stored: a user presses the AI button. |
| What is sent | The text the user works on, or the receipt picture. See AI data flows. |
| How to turn it off | Settings, AI: turn it off or remove the key. |
| Without it | The buttons say AI is unavailable. |
| Limits | Third party: the AI provider, under your contract with it. Its retention is not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [docs/services/llm_providers.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/services/llm_providers.py#L260-L471), [docs/services/llm_providers.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/services/llm_providers.py#L629-L715), [docs/services/ai_guard.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/services/ai_guard.py#L186-L284) |

### ai-local-model

| | |
|---|---|
| Destination | The Ollama address you enter, default http://localhost:11434 |
| Purpose | OPTIONAL AI with a model on your own server. Optional. |
| Started by | docs/services/llm_providers.py, psa_ai/services/gateway.py |
| When | As for the other two, when Ollama is selected. |
| What is sent | The same text, to your own server. |
| How to turn it off | Settings, AI: turn it off. |
| Without it | AI features say they are unavailable. |
| Limits | An address on another machine sends the text there, without encryption when it starts with http. None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [docs/services/llm_providers.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docs/services/llm_providers.py#L476-L542) |

### ai-property-import

| | |
|---|---|
| Destination | The public page a user enters, HTTP or HTTPS; then https://api.anthropic.com, TCP 443 |
| Purpose | OPTIONAL AI that reads building details from a public property page. Optional. |
| Started by | locations/services/property_url_importer.py |
| When | Only when AI is on and an Anthropic key is stored: a user enters an address of a page. |
| What is sent | The address and up to 50,000 characters of the public page. |
| How to turn it off | Settings, AI: turn it off or remove the Anthropic key. |
| Without it | Building details are entered by hand. |
| Limits | It always uses Anthropic, also when another provider is selected. Third party: the AI provider, under your contract with it. Its retention is not known to the project. Read from the source; not observed on the network. Refused for a customer that is excluded from AI or limited to local models. |
| On after installation | No |
| Source | [locations/services/property_url_importer.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/services/property_url_importer.py#L25-L175), [locations/views.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/locations/views.py#L866-L938) |

### receipt-text-recognition

| | |
|---|---|
| Destination | Google Cloud Vision, an address chosen by its library, TCP 443 |
| Purpose | Reads the text of a fuel receipt photo. Optional. |
| Started by | api_mobile/views_ocr.py |
| When | Only when AI is on, OCR_PROVIDER=cloudvision is set in .env and the Google library and credential were installed by hand: a user of the mobile app photographs a receipt. |
| What is sent | The receipt picture. |
| How to turn it off | Settings, AI: turn it off, or remove OCR_PROVIDER from .env. |
| Without it | The user types the values. |
| Limits | Up to 3.17.931 this setting was separate from the AI switch. Third party: Google, under your contract. Its retention is not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [api_mobile/views_ocr.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/api_mobile/views_ocr.py#L42-L80) |

### credential-tests

| | |
|---|---|
| Destination | The provider whose key is tested, HTTPS 443 |
| Purpose | Tests a key an administrator entered. Optional. |
| Started by | core/services/api_key_validator.py, core/settings_views |
| When | An administrator presses Test. |
| What is sent | The key and a minimal request. |
| How to turn it off | Do not press Test. |
| Without it | The key cannot be tested. |
| Limits | Third party: retention and use by the recipient are not known to the project. Read from the source; not observed on the network. |
| On after installation | No |
| Source | [core/services/api_key_validator.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/services/api_key_validator.py#L16-L201) |

## On the server itself

### local-services

| | |
|---|---|
| Destination | The database (SQLite file, or MariaDB/MySQL on TCP 3306), Redis (TCP 6379) if configured, DNS (port 53) |
| Purpose | Stores the data and resolves names. Optional: a database is required; Redis is not. |
| Started by | config/settings.py, docker-compose.yml |
| When | Always. |
| What is sent | All application data, to the database you run. |
| How to turn it off | Not applicable. |
| Without it | The application does not start without its database. |
| Limits | If the database is on another host, the connection leaves this server unencrypted unless DB_TLS=verify is set (off by default); then it is encrypted and the certificate and name of the server are checked. This was tried with MariaDB on the same machine, not with a hosted database or a MySQL server. None; the work is done on a system you run. Read from the source; not observed on the network. |
| On after installation | Yes |
| Source | [config/settings.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/config/settings.py), [docker-compose.yml](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/docker-compose.yml), [config/db_tls.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/config/db_tls.py), [core/tests/test_db_tls_157.py](https://github.com/agit8or1/clientst0r/blob/aac8b58d0698200ac2e26bb9f5a79ccedb02a1b9/core/tests/test_db_tls_157.py) |

## Observed on a throwaway installation

On 2026-12-29 a throwaway installation of this build ran the scenarios below. Every attempt to send something was refused by the test, so nothing reached another computer. The table shows the names the software asked for.

* Commit: `dd80a263d807504819afb73bc53eea4bc4e93ebe`
* Date: 2026-12-29T23:19:47Z
* System: Linux, Python 3.12, SQLite, native installation, new keys, no integrations, no mail server, AI off
* Command: `scripts/security/outbound_observe.py`

| Scenario | What ran | Outside names looked up | Outside addresses |
|---|---|---|---|
| Installation steps | Database creation, starter content and page files. Downloading packages is not part of this. | none | none |
| Start | The web server with two workers, 30 seconds without a visitor. | none | none |
| Scheduler, empty installation | One pass with all 96 tasks that are on by default made due. | `api.github.com`, `download.db-ip.com`, `pypi.org` | none |
| Page views | Sign-in, dashboard, ticket list, one ticket, password form and about page, built by the server. | none | none |
| Scheduler, made-up data | Three passes with the same 96 tasks after adding a customer, a location, a ticket, a password, a website to monitor, a domain with scheduled discovery on and an article with a link. All names from the three passes together. | `_dmarc.customer-domain.example.com`, `_mta-sts.customer-domain.example.com`, `api.github.com`, `api.pwnedpasswords.com`, `customer-domain.example.com`, `data.iana.org`, `download.db-ip.com`, `linked.example`, `monitored.example`, `pypi.org` | none |

| Page as sent by the server | Outside hosts the page loads from | Hosts in the scripts and styles it uses |
|---|---|---|
| about | none | none |
| dashboard | none | `*.tile.openstreetmap.org` |
| login | none | none |
| ticket | none | none |
| tickets | none | none |
| vault item form | `api.pwnedpasswords.com` | none |

Limits of this observation:

* It covers this build, this day and these scenarios. Another setup can make other connections.
* Because names were never answered, connections that would follow a successful answer were not seen: redirects, further requests and, for a domain, the registry and the site itself.
* The 16 tasks that are off by default did not run. No integration, mail, message, AI, payment or backup destination was configured, so none of those was seen.
* In each pass 95 tasks finished and one failed: the country database download, because the test refused its connection.
* One starter content command, populate_msp_kb, stopped with an error during the installation steps.
* The page views used the test client of the framework with the second-factor step left out. No browser ran: browser destinations were read from the page and from the scripts and styles it names.
* The two scheduler scenarios with and without data ran on the same installation. Saving a customer address in a form, which asks an address lookup service, was not part of it.
* The scenarios with made-up data were repeated on the installation of the first run after the test script was corrected. The corrected script was not run again from the start.
* Programs that need administrator rights cannot work under this test. Commands run by the system package manager are therefore not covered.
* Names ending in .example and example.com are made up or reserved for examples.

## Keeping this list current

`python3 scripts/security/outbound_scan.py` compares the source with `security/trust/outbound-allowlist.json` and
fails when a new host or a new place that can open a connection appears. `--limits` prints what it can't see, for
example addresses an administrator enters and what other programs contact.
