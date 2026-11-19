# Using the app from a phone

Maj Management CMMS runs on your Windows computer. A phone can reach it in two ways. Both
require signing in with a user account, as on the computer.

| | Same Wi-Fi (quick test) | Tailscale (works on any network) |
|---|---|---|
| Works when the computer moves to another Wi-Fi | No. The address changes, and some networks block device-to-device traffic. | Yes. The address stays the same. |
| Works on cellular data | No | Yes |
| Phone barcode and QR scanning | No (phone browsers only allow the camera on HTTPS) | Yes (the address is HTTPS) |
| Setup | Turn on one switch | Install Tailscale on both devices, run one command |
| Who can reach it | Anyone on the same network who has the address | Only devices signed in to your Tailscale account |

**Recommended for testing away from the office: Tailscale.**

---

## Option 1: Same Wi-Fi (quick test)

1. Close the app if it is running.
2. Open the data folder: press Windows key + R, type `%LOCALAPPDATA%\MMB Maint`, press Enter.
3. Create an empty file named `phone-access.txt` in that folder.
   (In Notepad: File > Save As, type `phone-access.txt`, choose "All files", Save.)
4. Start the app. The window shows an address such as `http://192.168.1.25:5000`.
5. Windows Firewall may ask whether to allow the app. Tick **Private networks** and click Allow.
   If you dismissed the prompt, search Windows for "Allow an app through Windows Firewall" and
   allow Maj Management CMMS Alpha on Private networks.
6. On the phone, connect to the same Wi-Fi, open a browser, and type the address from step 4.
7. Sign in with your user name and password.

**Turn it off:** delete `phone-access.txt` and restart the app. The default is off.

**Limits**
- Phone access is only switched on after the first sign-in has been set up at the computer. On a
  brand-new install, the window says so and waits.
- The address changes when the computer joins a different network. Check the window each time.
- If the phone cannot reach the address, the network may isolate devices (common in hotels,
  cafés and guest Wi-Fi). Use Option 2 instead.
- Do not use this option on a public network.

---

## Option 2: Tailscale (works on any network)

Tailscale creates a private network between your devices. Only devices signed in to your account
can reach the app. Nothing is published to the internet.

### Part A: One-time setup (about 15 minutes)

**On the Windows computer**

1. Go to https://tailscale.com/download and install Tailscale for Windows.
2. Sign in. Use a Google, Microsoft or Apple account you will keep. Use the same account on the phone.
3. Turn on HTTPS certificates. In a browser, open https://login.tailscale.com/admin/dns and:
   - Turn on **MagicDNS**.
   - Under **HTTPS Certificates**, click **Enable HTTPS**.
   Tailscale needs these so the phone gets a secure address. Both are free for personal use.

**On the phone**

4. Install the **Tailscale** app (App Store or Google Play).
5. Sign in with the same account. Turn the Tailscale switch on.

**Check:** on the computer, the Tailscale icon in the system tray should show the computer as
connected, and the admin page at https://login.tailscale.com/admin/machines should list both devices.

### Part B: Run the app and share it (each time you want phone access)

6. Start Maj Management CMMS Alpha. Leave it running. It stays on this computer only, which is the default.
7. Open PowerShell (Windows key, type `powershell`, press Enter) and run:

   ```
   tailscale serve --bg 5000
   ```

   This gives the app a secure address for your Tailscale devices. If your version of
   Tailscale reports a different syntax, run `tailscale serve --help` and use the form it shows
   for "forward HTTPS to a local port 5000".
8. Run `tailscale serve status`. It prints an address that starts with `https://` and ends in
   `.ts.net`. Copy it.
9. On the phone, with Tailscale on, open that address and sign in.

**Camera scanning:** because the address is HTTPS, the phone browser allows the camera. Use the
Scan a code page and allow camera access when the browser asks.

**Stop sharing:** run `tailscale serve reset` in PowerShell. The app keeps running on the computer.

### Part C: Before you give it to anyone else

- Sign in on the computer first, so the admin account exists. Anyone who reaches the app before an
  admin account exists can create one. Tailscale serve makes the phone's requests look like they come
  from the computer, so the "set up the first account here" check cannot tell them apart.
- Give each person their own account and the smallest role they need (Technician or Viewer).
  Only people you have added to your Tailscale account can reach the app at all.
- Turn off Tailscale sharing (`tailscale serve reset`) when you are not using it.

---

## Troubleshooting

| Problem | What to try |
|---|---|
| Phone says the page can't be reached (same Wi-Fi) | Check the address in the app window. Check that Windows Firewall allows the app on Private networks. Check the phone is on the same Wi-Fi, not a guest network. |
| `phone-access.txt` is there but the window says access is OFF | The first sign-in has not been set up yet on this computer. Sign in on the computer once. |
| Tailscale address does not load | Check Tailscale is on for both devices (system tray icon, phone app). Check `tailscale serve status` still lists the address. Check the app is running. |
| Phone says "not secure" for the Tailscale address | Check HTTPS Certificates is enabled in the Tailscale admin page (step 3). |
| Camera does not open on the phone | Use the `https://…ts.net` address, not the plain `http://` address. Allow camera access in the phone browser settings. |
| Address changed | This is normal on Option 1 when the computer joins another network. Tailscale addresses do not change. |
