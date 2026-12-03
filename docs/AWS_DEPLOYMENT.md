# Hosting Maj Management CMMS on AWS (proof of concept)

This guide sets up the app for a proof of concept at `maint.majmgmt.com`, with HTTPS, on AWS. It is written for one to five people. You need to be comfortable with a terminal and SSH.

The proof of concept runs in your own AWS account. If it is approved, the same design moves to the company's AWS account (section 17).

**Status:** this has not been run end to end. Treat the first complete run as the test. Items I could not confirm are marked **(check)**.

## 1. What you are building

```
Browser ──HTTPS──▶ maint.majmgmt.com      (company DNS: CNAME → dxxxx.cloudfront.net)
                        │
                        ▼
              CloudFront distribution      (TLS certificate from ACM, caching OFF)
                        │  HTTP, port 80, over AWS's network
                        ▼  allowed only from CloudFront's address list
        ┌──────────────────────────────────────────────┐
        │ EC2 server (Ubuntu), Elastic IP attached      │
        │  nginx :80  → adds the headers the app needs  │
        │     │                                         │
        │     ▼ 127.0.0.1:8000                          │
        │  gunicorn → the app (one process)             │
        │     │                                         │
        │  SQLite file + uploads  /var/lib/mmb          │
        │  timers: midnight PM run, nightly backup      │
        └──────────────────────────────────────────────┘
```

Why this design: CloudFront needs its origin to be an AWS DNS name, and a server with an Elastic IP has one (its "public DNS" name). A raw IP address can't be used as a CloudFront origin. Lightsail gives an IP only, so this design uses EC2.

**A note on encryption:** the HTTPS certificate sits on CloudFront, so visitors are encrypted end to end up to CloudFront. The leg from CloudFront to the server is plain HTTP inside AWS's network. The server's security group accepts only CloudFront's addresses on port 80, so nothing else can reach it. Any other reach to the server is blocked, and this is the control that matters, so test it (section 9).

## 2. Costs for the proof of concept

| Item | Approximate cost | Source |
| --- | --- | --- |
| EC2 t4g.micro, on demand | about $6/month | Third-party calculator, $0.0084/hour: [Holori](https://calculator.holori.com/aws/ec2/t4g.micro/us-east-1). Check AWS's price page. |
| Elastic IP / public IPv4 address | $0.005/hour, about $3.65/month | [AWS blog](https://aws.amazon.com/th/blogs/aws/new-aws-public-ipv4-address-charge-public-ip-insights/). New accounts get 750 free hours a month for 12 months. |
| EBS volume, 20 GB gp3 | a few dollars a month **(check)** | AWS pricing page |
| CloudFront | free for this scale | Free tier: 1 TB transfer and 10 million requests a month, [AWS CloudFront pricing](https://aws.amazon.com/cloudfront/pricing/pay-as-you-go) |
| ACM certificate | free **(check)** | AWS ACM pricing page |
| Let's Encrypt | not used in this design | |
| Daily volume snapshots | extra, check price first | |

Set a billing alert at $10 before you start (AWS Billing console). If your account is on the free tier, the first 12 months may cost less than the totals above. Check your Free Tier page.

## 3. Before you start

- AWS account with billing enabled and a billing alert set.
- Your SSH key pair. Create one in EC2 when you launch the server and keep the `.pem` file safe.
- The company's DNS contact, to add two records (section 10).
- The app release zip, for example `Maj Management CMMS Alpha 1.08.zip`.
- Choose **us-east-1 (N. Virginia)** for the server. The CloudFront certificate must be in us-east-1 regardless, and keeping everything in one region is simpler.

Commands in this guide are for Ubuntu. Lines starting with `$` are typed on the server. Text in `[brackets]` is a placeholder. The two names used throughout:
- `[ORIGIN_DNS]`: the server's public DNS name, from the EC2 console (section 4).
- `[CLOUDFRONT_HOST]`: the distribution's domain name, `dxxxx.cloudfront.net` (section 9b).

## 4. Launch the server

1. **EC2 → Launch instance.**
   - Name: `mmb-poc`.
   - AMI: **Ubuntu Server 24.04 LTS, 64-bit (Arm)**. This matches the t4g instance type.
   - Instance type: **t4g.micro**.
   - Key pair: create one and download it.
   - Storage: **20 GB gp3**.
2. **Security group** (create a new one, `mmb-origin`):
   - Inbound **SSH (22)**: source **My IP** only.
   - Inbound **HTTP (80)**: source **the managed prefix list `com.amazonaws.global.cloudfront.origin-facing`**, not "anywhere". Choose it from the list of prefix lists in the source box, or find its ID under VPC → Managed prefix lists in the same region. [AWS: limit access to CloudFront origins](https://aws.amazon.com/blogs/networking-and-content-delivery/limit-access-to-your-origins-using-the-aws-managed-prefix-list-for-amazon-cloudfront)
   - No port 443 and no other ports.
3. Launch.
4. **Elastic IP:** EC2 → Elastic IPs → Allocate, then Associate it with `mmb-poc`. The address stays the same across stops and starts, and so does its public DNS name.
5. **Copy the public DNS name** shown for the instance (or the Elastic IP's details). It looks like `ec2-[address].compute-1.amazonaws.com` in us-east-1 **(check the exact format in your console)**. This is `[ORIGIN_DNS]`.

Connect:

```
$ ssh -i [path-to-key.pem] ubuntu@[ORIGIN_DNS]
```

## 5. Prepare the server

```
$ sudo apt update && sudo apt upgrade -y
$ sudo apt install -y python3-venv python3-pip nginx sqlite3 unzip unattended-upgrades
$ sudo dpkg-reconfigure -plow unattended-upgrades    # answer Yes
$ sudo timedatectl set-timezone America/New_York
```

A small swap file protects a 1 GB server from running out of memory during reports:

```
$ sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile
$ sudo mkswap /swapfile && sudo swapon /swapfile
$ echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

Create the service account and folders:

```
$ sudo useradd --system --home /opt/mmb-maint --shell /usr/sbin/nologin mmb
$ sudo mkdir -p /opt /etc/mmb /var/lib/mmb/uploads /var/backups/mmb
$ sudo chown -R mmb:mmb /var/lib/mmb /var/backups/mmb
```

## 6. Install the app

From your computer, copy the zip to the server (run this in the folder that holds the zip):

```
$ scp -i [path-to-key.pem] "Maj Management CMMS Alpha 1.08.zip" ubuntu@[ORIGIN_DNS]:/tmp/
```

On the server:

```
$ sudo unzip -q "/tmp/Maj Management CMMS Alpha 1.08.zip" -d /opt/
$ sudo mv "/opt/Maj Management CMMS Alpha 1.08" /opt/mmb-1.08
$ sudo ln -sfn /opt/mmb-1.08 /opt/mmb-maint
$ sudo python3 -m venv /opt/mmb-1.08/.venv
$ sudo /opt/mmb-1.08/.venv/bin/pip install -r /opt/mmb-1.08/requirements.txt gunicorn
```

The code stays owned by root. Only the data folders belong to `mmb`, so the app cannot change its own code. Each version has its own folder, so upgrades and rollbacks are a one-line change (section 13).

## 7. Settings, first administrator, and the app service

Generate the two secrets:

```
$ python3 -c "import secrets; print(secrets.token_urlsafe(48))"    # MMB_SECRET_KEY
$ python3 -c "import secrets; print(secrets.token_urlsafe(18))"    # MMB_SETUP_CODE
```

Create the settings file:

```
$ sudo nano /etc/mmb/mmb.env
```

```
MMB_HOSTED=1
MMB_SECRET_KEY=[first value, at least 32 characters]
MMB_SETUP_CODE=[second value, at least 16 characters]
DATABASE_URL=sqlite:////var/lib/mmb/mmb.db
MMB_UPLOADS=/var/lib/mmb/uploads
MMB_OUTBOX=/var/lib/mmb/outbox
MMB_TIMEZONE=America/New_York
MMB_DEV_SWITCHER=0
```

- `MMB_HOSTED=1` turns on secure cookies, the 8-hour session limit, and trust in the proxy headers. The app refuses to start with the default secret or one under 32 characters.
- `MMB_DEV_SWITCHER` must stay `0`. It would let anyone act as any person without signing in.
- Remove `MMB_SETUP_CODE` after the first sign-in (section 7, "Create the database and the first administrator"). It is harmless to leave, since the setup form closes once any password exists.

```
$ sudo chown root:mmb /etc/mmb/mmb.env
$ sudo chmod 640 /etc/mmb/mmb.env
```

A helper that runs app commands with the settings loaded:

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

**Create the database and the first administrator** (command line; this does not depend on the web form):

```
$ sudo -u mmb /usr/local/bin/mmb-flask init-db
$ sudo -u mmb /usr/local/bin/mmb-flask set-sign-in siteadmin --name "Site Administrator" --role Administrator
```

The command asks for a password twice, hidden. Do not run `flask seed`; it loads demo data.

**Run the app as a service:**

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

One worker with threads is deliberate: the sign-in lockout counter lives in memory, and each worker would keep its own copy.

```
$ sudo systemctl daemon-reload
$ sudo systemctl enable --now mmb
$ curl -sI http://127.0.0.1:8000/login | head -1     # expect HTTP/1.1 200 OK
```

If it fails: `sudo journalctl -u mmb -n 50 --no-pager`.

## 8. nginx on the server (origin)

nginx listens on port 80 and passes requests to the app. It reads the headers CloudFront sends so that the app knows the visitor used HTTPS.

```
$ sudo nano /etc/nginx/sites-available/mmb
```

```nginx
# Use CloudFront's record of the visitor's scheme; fall back to http if it is missing.
map $http_cloudfront_forwarded_proto $mmb_proto {
    default $http_cloudfront_forwarded_proto;
    ""      http;
}

server {
    listen 80 default_server;
    server_name _;

    client_max_body_size 25m;   # the app accepts uploads up to 25 MB

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Proto $mmb_proto;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_read_timeout 60s;
    }
}
```

Notes on the headers:
- `X-Forwarded-Proto` comes from `CloudFront-Forwarded-Proto`, which CloudFront does send ([AWS: CloudFront request headers](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/adding-cloudfront-headers.html)). Without it, the app would think visitors use plain HTTP.
- `X-Forwarded-For` here is CloudFront's address, not the visitor's. The app uses client addresses only for a local-setup check that doesn't apply in hosted mode, so this does not matter for the proof of concept.
- `X-Forwarded-Host` depends on CloudFront forwarding the visitor's `Host` header, which the `AllViewer` request policy does (section 9).

```
$ sudo rm -f /etc/nginx/sites-enabled/default
$ sudo ln -sf /etc/nginx/sites-available/mmb /etc/nginx/sites-enabled/mmb
$ sudo nginx -t
$ sudo systemctl reload nginx
```

Test on the server: `curl -sI -H "CloudFront-Forwarded-Proto: https" http://127.0.0.1/login | head -1` should return `200 OK`.

## 9. CloudFront distribution

Create the certificate first (step 9a), then the distribution (9b), then the company records (section 10).

### 9a. Certificate

1. Switch the console region to **US East (N. Virginia)**. The certificate must be in this region for CloudFront ([AWS: CloudFront certificate requirements](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/cnames-and-https-requirements.html)).
2. **Certificate Manager → Request a public certificate.** Domain: `maint.majmgmt.com`. Validation: **DNS**.
3. ACM shows a CNAME record name and value to add. Keep the page open. The company adds the record in section 10. The certificate changes to **Issued** after that.

### 9b. Distribution

1. **CloudFront → Create distribution.**
2. **Origin:**
   - Origin domain: `[ORIGIN_DNS]` (type it in, or pick it from the list).
   - Protocol: **HTTP only**.
   - HTTP port: 80.
   - Response timeout: **60 seconds** (the default is 30; reports can take up to 20 seconds) **(check the option name in the console)**.
3. **Default cache behavior:**
   - Viewer protocol policy: **Redirect HTTP to HTTPS**.
   - Allowed HTTP methods: **GET, HEAD, OPTIONS, PUT, POST, PATCH, DELETE** (the app saves with POST and PUT-style requests).
   - Cache policy: **CachingDisabled** (managed). The app's pages are personal and change often, so caching must stay off.
   - Origin request policy: **AllViewer** (managed). It forwards all headers, cookies and query strings, including `Host` ([AWS: managed origin request policies](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-origin-request-policies.html)). Sign-in cookies depend on it.
4. **Settings:**
   - Alternate domain name (CNAME): `maint.majmgmt.com`.
   - Custom SSL certificate: the certificate from step 9a (it must show **Issued**, or it will not appear in the list).
   - Price class: the cheapest class that includes North America, since all users are in the US **(check the names in the console)**.
   - Web Application Firewall: **off** for the proof of concept.
5. **Create distribution.** It takes a few minutes to deploy. Note its **Distribution domain name** (`[CLOUDFRONT_HOST]`, for example `dxxxx.cloudfront.net`).

Test the path before any DNS work. Use the CloudFront name directly (the certificate is for `maint`, so a browser warning is expected here):

```
$ curl -sI https://[CLOUDFRONT_HOST]/login | head -1     # expect HTTP/2 200
```

## 10. Company DNS records (two, one time)

Send this to the company's DNS contact:

> Please add two DNS records for `majmgmt.com`:
>
> 1. **Certificate validation:** CNAME `[ACM name from the certificate page]` → `[ACM value from the certificate page]`. This proves we control the name for a certificate. It does not send any traffic.
> 2. **Application:** CNAME `maint.majmgmt.com` → `[CLOUDFRONT_HOST]`, TTL 300 seconds.
>
> Please don't add any other records for `maint`.

After it's added, check from your computer:

```
$ nslookup maint.majmgmt.com          # should show [CLOUDFRONT_HOST]
$ nslookup [ACM validation name]      # should show the ACM value
```

Once the certificate shows **Issued** in the console, the distribution picks it up. Then:

```
$ curl -sI https://maint.majmgmt.com/login | head -1     # expect HTTP/2 200
```

Open `https://maint.majmgmt.com` in a browser and sign in. The browser should show a padlock with no warnings.

## 11. Check that the server is locked to CloudFront

From your computer, try the server directly:

```
$ curl -m 10 -sI http://[ORIGIN_DNS]/login | head -1
```

It should **time out or fail**, because your computer is not a CloudFront address. The same request through `https://maint.majmgmt.com/login` must work. If the direct request works, the security group is wrong: fix it before going further.

## 12. Daily PM run and backups

Nothing runs the preventive maintenance job on a server by itself. This timer does.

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

Backups: a nightly copy of the database and uploads on the same volume, kept for 14 days.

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

Turn the timers on and run the backup once to test:

```
$ sudo systemctl daemon-reload
$ sudo systemctl enable --now mmb-pm.timer mmb-backup.timer
$ sudo systemctl start mmb-backup.service
$ ls -lh /var/backups/mmb
```

Local copies are lost if the volume is lost. For the proof of concept, also take an **EBS snapshot** of the volume, either manually before each change or with Amazon Data Lifecycle Manager (check its price first). Those snapshots are the real protection.

**Test a restore once** before relying on it: stop `mmb`, copy the newest backup over `/var/lib/mmb/mmb.db`, fix the owner (`sudo chown mmb:mmb`), start `mmb`, sign in and check the data.

## 13. Upgrading

1. Back up: `sudo systemctl start mmb-backup.service`, and take an EBS snapshot.
2. Unpack the new version next to the old one and build its environment (the same commands as section 6, with the new version number).
3. Switch over:
   ```
   $ sudo systemctl stop mmb
   $ sudo ln -sfn /opt/mmb-[new version] /opt/mmb-maint
   $ sudo systemctl start mmb
   ```
4. Sign in and run the checks in section 14.

CloudFront needs no change, and no cache needs clearing, since caching is off.

Rollback: stop the service, point `/opt/mmb-maint` back at the old folder, start it. **Database migrations are one-way.** If the new version changed data, also restore the backup from step 1. The CHANGELOG says when a version changes existing data.

## 14. Checks after any change

- Sign in, sign out, and sign in again, through `https://maint.majmgmt.com`.
- Sign in as a second person (create one under Users) to confirm a second sign-in works.
- Open a work order, change its status, and confirm the change shows in the audit log.
- Open a PM schedule and confirm its next due date.
- Run a report in the Report builder and export it to Excel.
- Upload a photo of about 15 MB to a work order. CloudFront's own request-size limit **(check)** must allow it. If the upload fails, a larger request limit is needed.
- Confirm the server is still locked (section 11).
- Check `sudo journalctl -u mmb -n 50 --no-pager` shows no errors.

## 15. Security checklist

- Security group: SSH from your IP only; port 80 from the CloudFront prefix list only; nothing else.
- SSH key login only. In `/etc/ssh/sshd_config`, set `PasswordAuthentication no` and `PermitRootLogin no`, then `sudo systemctl restart ssh`. Keep your current session open until a new login works.
- `/etc/mmb/mmb.env` is readable only by root and `mmb`. Never paste its contents into email or chat.
- `MMB_HOSTED=1` and `MMB_DEV_SWITCHER=0` stay as they are.
- Strong passwords for every account. Five wrong attempts lock the sign-in name for 15 minutes.
- Remove `MMB_SETUP_CODE` from the settings file after the first administrator exists, then restart `mmb`.
- Automatic security updates stay on (section 5).
- The proof of concept has no Web Application Firewall. Add one before real users depend on the system (costs extra).

## 16. Known limits

- **Traffic from CloudFront to the server is not encrypted.** It's limited to CloudFront's addresses by the security group. Upgrading this needs a certificate for a name that resolves to the server, which AWS-provided names can't get.
- **If the Elastic IP is released**, the server's public DNS name changes and the CloudFront origin must be updated. Keep the address attached.
- **One database file on one server.** Fine for five people. Move to PostgreSQL (`DATABASE_URL`) before growing beyond that.
- **Uploads stay on the server's volume.** Watch free space with `df -h`.
- **No password reset by email.** An administrator sets a new password for a locked-out person on the Users page.
- **No email** until the `MMB_SMTP_*` settings are filled in.
- **The sign-in lockout is per process**, so it resets on restart.
- **Not run end to end.** Section 14 is the first real test.

## 17. Moving to the company's AWS account later

CloudFront can move an alternate domain name (`maint.majmgmt.com`) from one distribution to another, including between accounts. For cross-account moves, a DNS record proves the domain's ownership ([AWS: moving alternate domain names](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/alternate-domain-names-move-create-target.html)). That lets you keep the same certificate and avoid a new validation.

Steps, in order:
1. In the company's account, build the same EC2 server, security group and settings (sections 4 to 8), with the same release version.
2. Copy the newest database backup and the uploads folder to the new server. Start the service, and run section 14's checks against the new server directly.
3. Ask the company for an ACM certificate in us-east-1, or move the existing certificate association, following the AWS procedure above **(check which applies)**.
4. Create the company's distribution with the same settings as section 9b, pointing at the new server's public DNS name.
5. Move the alternate domain name to the new distribution, then ask the company to add the verification record if AWS requires it.
6. Change the `maint` CNAME target to the new distribution's name if it differs. **Lower the TTL to 300 seconds a day before the change.** After the change, the old server can be stopped.

Expect a short window during the switch. Test the whole path in a staging name first if the company allows it **(check with them)**.

## 18. Quick reference

| Task | Command |
| --- | --- |
| Restart the app | `sudo systemctl restart mmb` |
| App log | `sudo journalctl -u mmb -n 100 --no-pager` |
| Run an app command | `sudo -u mmb /usr/local/bin/mmb-flask [command]` |
| Set or reset a sign-in | `sudo -u mmb /usr/local/bin/mmb-flask set-sign-in [name]` |
| Run the PM job now | `sudo systemctl start mmb-pm.service` |
| Back up now | `sudo systemctl start mmb-backup.service` |
| Check the origin lock | `curl -m 10 -sI http://[ORIGIN_DNS]/login` (should fail) |
| Check the site | `curl -sI https://maint.majmgmt.com/login` (should be 200) |
| Disk space | `df -h /` |
