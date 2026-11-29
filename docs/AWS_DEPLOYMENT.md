# Hosting Maj Management CMMS on AWS Lightsail

This guide sets up the app on one small AWS Lightsail server, reachable at `maint.majmgmt.com`, with HTTPS. It is written for a pilot of one to five people. It assumes you can use a terminal and SSH, but nothing more.

Not yet tested end to end. Follow it once on a test server before you rely on it, and note anything that differs.

## 1. What you are building

```
Browser ──HTTPS──▶ maint.majmgmt.com (company DNS: A record)
                        │
                        ▼ static IP (Lightsail, free while attached)
        ┌────────────────────────────────────────────┐
        │ Lightsail instance, Ubuntu, $7/month plan  │
        │  nginx :443 (HTTPS, Let's Encrypt)         │
        │     │                                      │
        │     ▼ 127.0.0.1:8000                       │
        │  gunicorn → the app (one process)          │
        │     │                                      │
        │  SQLite file + uploads folder              │
        │  /var/lib/mmb                              │
        │                                            │
        │  systemd timers: midnight PM run,          │
        │                  nightly backup            │
        └────────────────────────────────────────────┘
```

Costs for the pilot: the $7/month Lightsail plan, a free static IP while it stays attached, and free Let's Encrypt certificates. Backups are extra if you turn on Lightsail snapshots (check the price on the Lightsail pricing page before you do). Keep the instance in the same AWS account as your snapshots.

## 2. Before you start

- An AWS account with billing enabled. Set a billing alert at $10 in the AWS Billing console.
- The company's DNS contact, to add one DNS record (step 4).
- Your SSH key pair. Lightsail creates one when you make the instance; keep the downloaded `.pem` file safe.
- The app release zip, for example `Maj Management CMMS Alpha 1.07.zip`.

Commands below are for Ubuntu. Lines starting with `$` are typed on the server. Lines in `[brackets]` are placeholders you replace.

## 3. Create the server

1. In the Lightsail console, **Create instance**. Pick the **Linux/Unix** platform, the **Ubuntu** blueprint (the current LTS version offered), and the **$7/month** plan (1 GB RAM, 40 GB SSD). Choose the US region closest to Philadelphia that Lightsail offers. Name it `mmb-maint`.
2. Under **Networking**, create a **static IP** and attach it to the instance. Note the address; it is `[SERVER_IP]` below.
3. Under the instance's **Networking** tab, set the firewall rules:
   - SSH (22): **restrict to your own IP address**, not "any".
   - HTTP (80) and HTTPS (443): any.
   - Remove any other open ports.
4. Under **Snapshots**, turn on **automatic snapshots**. These are your main backup. Check the price first.

Connect:

```
$ ssh -i [path-to-key.pem] ubuntu@[SERVER_IP]
```

Update the system and install what the app needs:

```
$ sudo apt update && sudo apt upgrade -y
$ sudo apt install -y python3-venv python3-pip nginx certbot python3-certbot-nginx sqlite3 unzip
$ sudo timedatectl set-timezone America/New_York
```

The timezone matters: the midnight PM run uses the server's clock.

Turn on automatic security updates:

```
$ sudo apt install -y unattended-upgrades
$ sudo dpkg-reconfigure -plow unattended-upgrades   # answer Yes
```

## 4. Point the name at the server (company DNS)

Ask the person who manages `majmgmt.com` to add one record:

> Please add a DNS **A** record:
> `maint.majmgmt.com` → `[SERVER_IP]`, TTL 300 seconds.
> Please don't add any other records for `maint`.

Why an A record and not a CNAME: a CNAME has to point to another hostname. Lightsail gives the server a static IP, not a hostname, so the record has to point at the IP.

Check it from your computer once it's added (this may take a few minutes):

```
$ nslookup maint.majmgmt.com
```

It should return `[SERVER_IP]`. Don't continue to step 9 (HTTPS) until it does.

## 5. Set up folders and a service account

```
$ sudo useradd --system --home /opt/mmb-maint --shell /usr/sbin/nologin mmb
$ sudo mkdir -p /opt /etc/mmb /var/lib/mmb/uploads /var/backups/mmb
$ sudo chown -R mmb:mmb /var/lib/mmb /var/backups/mmb
```

## 6. Install the app

Copy the zip to the server from your computer (run this on your computer, in the folder with the zip):

```
$ scp -i [path-to-key.pem] "Maj Management CMMS Alpha 1.07.zip" ubuntu@[SERVER_IP]:/tmp/
```

On the server:

```
$ sudo unzip -q "/tmp/Maj Management CMMS Alpha 1.07.zip" -d /opt/
$ sudo mv "/opt/Maj Management CMMS Alpha 1.07" /opt/mmb-1.07
$ sudo ln -sfn /opt/mmb-1.07 /opt/mmb-maint
```

Keeping each version in its own folder (`mmb-1.07`, `mmb-1.08`, ...) and pointing `/opt/mmb-maint` at the current one makes upgrades and rollbacks a one-line change (section 14).

Create the Python environment and install the app plus the production server (gunicorn is for Linux, so it's installed here, not in `requirements.txt`):

```
$ sudo python3 -m venv /opt/mmb-1.07/.venv
$ sudo /opt/mmb-1.07/.venv/bin/pip install -r /opt/mmb-1.07/requirements.txt gunicorn
```

The code stays owned by root and only the data folders belong to `mmb`, so the app can't change its own code.

## 7. Create the settings file

Generate the two secrets:

```
$ python3 -c "import secrets; print(secrets.token_urlsafe(48))"    # use for MMB_SECRET_KEY
$ python3 -c "import secrets; print(secrets.token_urlsafe(18))"    # use for MMB_SETUP_CODE
```

Create `/etc/mmb/mmb.env`:

```
$ sudo nano /etc/mmb/mmb.env
```

Contents (replace the two placeholders):

```
MMB_HOSTED=1
MMB_SECRET_KEY=[first generated value, at least 32 characters]
MMB_SETUP_CODE=[second generated value, at least 16 characters]
DATABASE_URL=sqlite:////var/lib/mmb/mmb.db
MMB_UPLOADS=/var/lib/mmb/uploads
MMB_OUTBOX=/var/lib/mmb/outbox
MMB_TIMEZONE=America/New_York
MMB_DEV_SWITCHER=0
```

Notes:
- `MMB_HOSTED=1` turns on secure cookies, the 8-hour session limit, and trust in the nginx headers. The app refuses to start if the secret key is the default or shorter than 32 characters.
- `DATABASE_URL` has four slashes before an absolute path. That's correct.
- `MMB_SETUP_CODE` is only used for the first sign-in. You can remove the line after step 9. It's harmless to leave, since the setup form closes once any password exists.
- `MMB_DEV_SWITCHER` must stay `0`. It lets anyone act as any person without signing in.
- Email settings (`MMB_SMTP_*`) aren't needed for the pilot. Leave them out.

Lock the file down so only root and the `mmb` user can read it:

```
$ sudo chown root:mmb /etc/mmb/mmb.env
$ sudo chmod 640 /etc/mmb/mmb.env
```

Create a helper that runs the app's commands with the settings loaded:

```
$ sudo nano /usr/local/bin/mmb-flask
```

```sh
#!/bin/sh
set -a
. /etc/mmb/mmb.env
set +a
cd /opt/mmb-maint && exec /opt/mmb-maint/.venv/bin/flask --app app "$@"
```

```
$ sudo chmod 755 /usr/local/bin/mmb-flask
```

## 8. Create the database and the first administrator

Creating the first sign-in can be done in two ways. Use either.

**Option A: on the server (recommended for the first admin).** This uses the command line, so it doesn't depend on the web form.

```
$ sudo -u mmb /usr/local/bin/mmb-flask init-db
$ sudo -u mmb /usr/local/bin/mmb-flask set-sign-in ryan --name "Ryan" --role Administrator
```

The command asks for a password twice, hidden. It is never written to a file.

**Option B: in the browser.** Start the service (step 9), open `https://maint.majmgmt.com/login` after HTTPS is working, enter the setup code from `/etc/mmb/mmb.env`, your name, a sign-in name and a password. This works on an empty database since 1.07.

Either way, do not run `flask seed`. It loads demo properties and fake work orders. The production database should start empty and hold only your real data.

## 9. Run the app as a service

```
$ sudo nano /etc/systemd/system/mmb.service
```

```ini
[Unit]
Description=Maj Management CMMS
After=network.target

[Service]
User=mmb
Group=mmb
WorkingDirectory=/opt/mmb-maint
EnvironmentFile=/etc/mmb/mmb.env
ExecStart=/opt/mmb-maint/.venv/bin/gunicorn -w 1 --threads 8 -b 127.0.0.1:8000 --access-logfile - "app:create_app()"
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/var/lib/mmb /var/backups/mmb
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

Why one worker with threads: the app keeps its sign-in lockout counter in memory, and each worker process would keep its own. One process with 8 threads is plenty for five people.

Start it:

```
$ sudo systemctl daemon-reload
$ sudo systemctl enable --now mmb
$ sudo systemctl status mmb --no-pager
$ curl -sI http://127.0.0.1:8000/login | head -1     # expect HTTP/1.1 200 OK
```

If it fails, read the log: `sudo journalctl -u mmb -n 50 --no-pager`.

The database tables are created the first time the app starts, so step 8 can be done before or after this step.

## 10. Put nginx in front (HTTP first)

```
$ sudo nano /etc/nginx/sites-available/mmb
```

```nginx
server {
    listen 80;
    server_name maint.majmgmt.com;

    client_max_body_size 25m;   # the app accepts uploads up to 25 MB

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
        proxy_read_timeout 60s;
    }
}
```

Enable it and remove the default site:

```
$ sudo ln -sf /etc/nginx/sites-available/mmb /etc/nginx/sites-enabled/mmb
$ sudo rm -f /etc/nginx/sites-enabled/default
$ sudo nginx -t
$ sudo systemctl reload nginx
```

Check from your computer: `http://maint.majmgmt.com/login` should show the sign-in page. If it doesn't, the DNS record (step 4) isn't live yet.

## 11. Turn on HTTPS

This needs the DNS record from step 4 to be working.

```
$ sudo certbot --nginx -d maint.majmgmt.com --redirect -m [your-email] --agree-tos --no-eff-email
```

Certbot rewrites the nginx file to serve HTTPS and redirect HTTP to it. The certificate renews itself. Test renewal:

```
$ sudo certbot renew --dry-run
```

The app's secure cookies only work over HTTPS, so sign-in fails if this step is skipped.

## 12. Daily preventive maintenance run

The app creates work orders for due PM schedules. On a laptop, the Windows launcher does this; on a server nothing does, so set up a timer:

```
$ sudo nano /etc/systemd/system/mmb-pm.service
```

```ini
[Unit]
Description=Create due preventive maintenance work orders

[Service]
Type=oneshot
User=mmb
Group=mmb
ExecStart=/usr/local/bin/mmb-flask generate-pm
```

```
$ sudo nano /etc/systemd/system/mmb-pm.timer
```

```ini
[Unit]
Description=Daily PM run

[Timer]
OnCalendar=*-*-* 00:05:00
Persistent=true

[Install]
WantedBy=timers.target
```

```
$ sudo systemctl daemon-reload
$ sudo systemctl enable --now mmb-pm.timer
$ systemctl list-timers mmb-pm.timer --no-pager
```

Running it more than once a day is harmless, so `Persistent=true` (run a missed job at the next boot) is safe.

## 13. Nightly backups

Lightsail snapshots protect against losing the whole server. These local copies protect against bad data changes and make single-file restores easy.

```
$ sudo nano /usr/local/bin/mmb-backup
```

```sh
#!/bin/sh
set -e
STAMP=$(date +%Y-%m-%d_%H%M)
DEST=/var/backups/mmb
sqlite3 /var/lib/mmb/mmb.db ".backup '$DEST/mmb-$STAMP.db'"
tar -czf "$DEST/uploads-$STAMP.tar.gz" -C /var/lib/mmb uploads
find "$DEST" -type f -mtime +14 -delete
```

```
$ sudo chmod 755 /usr/local/bin/mmb-backup
```

Schedule it at 01:30 daily, the same way as the PM timer:

```
$ sudo nano /etc/systemd/system/mmb-backup.service
```

```ini
[Unit]
Description=Back up the CMMS database and uploads

[Service]
Type=oneshot
User=mmb
Group=mmb
ExecStart=/usr/local/bin/mmb-backup
```

```
$ sudo nano /etc/systemd/system/mmb-backup.timer
```

```ini
[Unit]
Description=Nightly CMMS backup

[Timer]
OnCalendar=*-*-* 01:30:00
Persistent=true

[Install]
WantedBy=timers.target
```

```
$ sudo systemctl daemon-reload
$ sudo systemctl enable --now mmb-backup.timer
$ sudo systemctl start mmb-backup.service      # run once now to test
$ ls -lh /var/backups/mmb
```

Keep local copies for 14 days. Local files are lost if the instance is lost, which is why the Lightsail snapshots matter.

**Test a restore once** before you rely on it:

```
$ sudo systemctl stop mmb
$ sudo cp /var/lib/mmb/mmb.db /var/lib/mmb/mmb-before-test.db
$ sudo cp /var/backups/mmb/[newest mmb-*.db file] /var/lib/mmb/mmb.db
$ sudo chown mmb:mmb /var/lib/mmb/mmb.db
$ sudo systemctl start mmb
```

Sign in and check the data looks right. Then remove the test copy: `sudo rm /var/lib/mmb/mmb-before-test.db`.

## 14. Upgrading to a new version

1. Take a backup now: `sudo systemctl start mmb-backup.service`, and take a manual Lightsail snapshot.
2. Copy the new zip to `/tmp/` and unpack it to a new folder, then create its environment:
   ```
   $ sudo unzip -q "/tmp/Maj Management CMMS Alpha 1.08.zip" -d /opt/
   $ sudo mv "/opt/Maj Management CMMS Alpha 1.08" /opt/mmb-1.08
   $ sudo python3 -m venv /opt/mmb-1.08/.venv
   $ sudo /opt/mmb-1.08/.venv/bin/pip install -r /opt/mmb-1.08/requirements.txt gunicorn
   ```
3. Switch over:
   ```
   $ sudo systemctl stop mmb
   $ sudo ln -sfn /opt/mmb-1.08 /opt/mmb-maint
   $ sudo systemctl start mmb
   ```
4. Check the sign-in page loads, sign in, and check the Users page opens.

Rollback: stop the service, point `/opt/mmb-maint` back at the previous folder, and start it again. **Database migrations are one-way.** If the new version changed the data, also restore the backup taken in step 1, or the older version may not work with the newer data. The release notes (CHANGELOG.md) say when a version changes existing data.

## 15. Smoke test after any change

- Sign in with your own account; sign out; sign in again.
- Sign in as a second person (create one from Users) to confirm a second sign-in works.
- Open a work order, change its status, and confirm the change appears in the audit log.
- Open a PM schedule and confirm its next due date shows.
- Run a report from the Report builder and export it to Excel.
- Confirm `http://maint.majmgmt.com` redirects to HTTPS and the certificate is valid.
- Check `sudo journalctl -u mmb -n 50` shows no errors.

## 16. Security checklist

- SSH: key login only. In `/etc/ssh/sshd_config`, set `PasswordAuthentication no` and `PermitRootLogin no`, then `sudo systemctl restart ssh`. Keep your existing session open until you've confirmed a new login works.
- Lightsail firewall: SSH limited to your IP; only 80 and 443 open to the world.
- `/etc/mmb/mmb.env` is readable only by root and `mmb`. Never paste its contents into email or chat.
- `MMB_DEV_SWITCHER` stays `0`. `MMB_HOSTED` stays `1`.
- Use strong passwords for every account. Repeated wrong passwords lock the sign-in name for 15 minutes.
- Remove `MMB_SETUP_CODE` from the settings file once the first administrator exists, and restart the service.
- Keep automatic security updates on (step 3).

## 17. Handing the server to the company later

If the company takes over the hosting, the moves are:

1. Take a final backup and a Lightsail snapshot.
2. Move the data to a new server built with this guide: copy the newest database backup and the uploads folder. Moving a Lightsail snapshot to another account is possible, but I haven't verified the steps, so check the AWS documentation first.
3. Ask the company's DNS contact to change the A record to the new server's IP. Nothing else in the app changes.
4. Rotate `MMB_SECRET_KEY` on the new server. Everyone signs in again.
5. Keep the old server running for a few days, then stop it.

## 18. Known limits for the pilot

- **One database file, one server.** Fine for five people. If the team grows, move to PostgreSQL (the app supports it through `DATABASE_URL`) and consider a larger server.
- **Uploads are stored on the server's disk.** Backups cover them, but storage space is limited to the 40 GB disk. Watch free space with `df -h`.
- **No password reset by email.** An administrator sets a new password for a locked-out person from the Users page.
- **No email from the app** until the `MMB_SMTP_*` settings are filled in.
- **The sign-in lockout is per process.** It resets when the service restarts. This is acceptable for a single-process server.
- **Not tested end to end on Lightsail.** The checks in section 15 are the first real test. Run them yourself before inviting users.

## 19. Quick reference

| Task | Command |
| --- | --- |
| Restart the app | `sudo systemctl restart mmb` |
| Read the app log | `sudo journalctl -u mmb -n 100 --no-pager` |
| Run an app command | `sudo -u mmb /usr/local/bin/mmb-flask [command]` |
| Set or reset a sign-in | `sudo -u mmb /usr/local/bin/mmb-flask set-sign-in [name]` |
| Run the PM job now | `sudo systemctl start mmb-pm.service` |
| Back up now | `sudo systemctl start mmb-backup.service` |
| Check certificate renewal | `sudo certbot renew --dry-run` |
| Check disk space | `df -h /` |
