# Maj Management CMMS Alpha 1.04

Maintenance management for the pilot building: properties, buildings, floors, units, rooms, equipment, work orders, preventive maintenance, requests from tenants and staff, time and costs, vendors, photos, and documents.

This is a proof of concept. It runs on one computer. People sign in with a password, and there is no Microsoft 365 sign-in yet. It isn't hosted anywhere.

See `CHANGELOG.md` for what's in this release and what isn't.

**Contents**
- Part 1: Clean install of 1.04 on Windows 11
- Upgrade from 1.03 to 1.04 (keeps your data, no reinstall)
- Upgrade from 1.02 to 1.03 (keeps your data, no reinstall)
- Upgrade from 1.01 to 1.02 (keeps your data, no reinstall)
- Uninstall the current version (before a clean install)
- Upgrade from 0.21 to 1.01 (keeps your data, no reinstall)
- Upgrade from 0.20 to 0.21 (keeps your data, no reinstall)
- Upgrade from 0.19 to 0.20 (keeps your data, no reinstall)
- Upgrade from 0.18 to 0.19 (keeps your data, no reinstall)
- Upgrade from 0.17 to 0.18 (keeps your data, no reinstall)
- Upgrade from 0.16 to 0.17 (keeps your data, no reinstall)
- Upgrade from 0.15 to 0.16 (keeps your data, no reinstall)
- Upgrade from 0.14 to 0.15
- Upgrade from 0.13 to 0.14
- Upgrade from 0.12 to 0.13
- Upgrade from 0.11 to 0.12
- Upgrade from 0.10 to 0.11
- Upgrade from 0.09 to 0.10
- Upgrade from 0.08 to 0.09
- Upgrade from 0.07 to 0.08
- Upgrade from 0.06 to 0.07
- Upgrade from 0.05 to 0.06
- Go back to 0.05
- Starting completely over

---

## Part 1: Clean install of 1.02 on a Windows 11 laptop

Use this when the laptop has no Maj Management program installed, or after you've uninstalled the old one (see **Uninstall the current version** below). Do these steps in order. You need an internet connection for steps 1 and 3, and about 15 minutes.

### Step 1: Install Python (once)

1. Go to **python.org/downloads** and download the latest Python 3 installer for Windows.
2. Run the installer. **On the first screen, tick "Add python.exe to PATH".**
3. Click **Install Now**, then close the installer.

To check it worked: open the Start menu, type `cmd`, press Enter, and type `python --version`. You should see a version number such as `Python 3.13.x`.

### Step 2: Unzip the package

1. Find **Maj Management CMMS Alpha 1.02.zip** in Downloads.
2. Right-click it and choose **Extract All**. Put the folder somewhere easy to find, such as Documents.
3. Open the new `mmb-maint` folder. You should see `README.md`, `requirements.txt`, `CHANGELOG.md`, and folders named `app`, `tests`, and `windows`.

### Step 3: Build the program (once)

1. In the `mmb-maint` folder, click the address bar, type `cmd`, and press Enter.
2. In the black window, type this and press Enter:
   ```
   windows\build_windows.bat
   ```
3. Wait a few minutes. The build creates a private Python environment in a `.venv` folder, downloads the packages listed in `requirements.txt` and PyInstaller, and packages everything into one program file. A lot of text will scroll by. That's normal.
4. When it finishes, you'll see `Built: ...\dist\Maj-Management-CMMS-Alpha-1.02.exe`.

If it stops with "Build failed," scroll up to the first red error, copy the last few lines of the window, and send them to the developer.

### Step 4: Run the program and set up sign-in

1. Open the `dist` folder and double-click **Maj-Management-CMMS-Alpha-1.02.exe**.
2. If Windows shows "Windows protected your PC," click **More info**, then **Run anyway**. This happens because the program isn't signed.
3. The first time, the window says it's loading the pilot data. When it says the app is running, your browser opens to **http://127.0.0.1:5000/login**.
4. **Set up sign-in (once).** The page says no one has a password yet. Choose **Site Administrator** in the Person box, type a sign-in name (for example `siteadmin`), and type a password of at least 8 characters, twice. Click **Set up sign-in**.
5. Sign in with that name and password. The dashboard opens.
6. **Keep the black program window open while you work.** Closing it stops the app.

Sign-in is set up from this computer only. Other people's passwords are set from **Users**.

### Step 5: Set up hourly rates (optional, for costs)

1. Open **Users**, and enter an hourly rate for each person who does work. Leave it blank for anyone who shouldn't have a cost.
2. Costs then appear on work orders and in **Costs**. Rates apply to time logged from that point on.

---

## What the first run creates

- The Ranstead, 1813 Ranstead St, Philadelphia, PA 19103, with the short code RANS
- A basement and floors 1 through 12. Floors 2–7 have nine units each (201–209 through 701–709), floors 8–12 have six each (801–806 through 1201–1206), and Floor 1 has nine common rooms (Mailroom, Elevator Lobby, Pet Wash Station, ADA Bathroom, Fire Control Center, Trash Room, Garage, Generator Room, Coffee Shop). The layout lives in `app/layout.py`.
- Equipment at property, building, floor, and unit levels
- Placeholder users: Site Administrator (Administrator), a property manager, two technicians, and a viewer. Placeholder people have no password until one is set on **Users**.
- Editable lists (classifications, trades, failure codes), and a weekly walkthrough checklist

## Where your data lives

Everything is stored in this folder on your laptop:

```
%LOCALAPPDATA%\MMB Maint
```

That's usually `C:\Users\<your name>\AppData\Local\MMB Maint`. It contains:

| File or folder | What it is |
|---|---|
| `mmb_maint.db` | All records: work orders, people, costs, schedules, sign-in passwords (stored as hashes only) |
| `uploads` | Every photo and document you add |
| `outbox` | Emails the app would send, saved as `.eml` files you can open (no mail server is set up in the alpha) |
| `secret.key` | Created on first run. Keeps sessions secure. |

**Don't delete this folder unless you want to lose all data.**

To open it: press **Windows key + R**, type `%LOCALAPPDATA%\MMB Maint`, and press **Enter**.

---

## Uninstall the current version

Use this before a clean install, or whenever you want the laptop to have no Maj Management program on it. It removes the program. Your data is removed only if you choose to.

**Step 1: Back up your data (recommended).**
1. Press **Windows key + R**, type `%LOCALAPPDATA%\MMB Maint`, and press **Enter**.
2. Click the folder once, press **Ctrl + C**, go to your Desktop, and press **Ctrl + V**.
3. Rename the copy to `MMB Maint backup` followed by the version you're leaving, for example `MMB Maint backup 0.06`.

**Step 2: Close the program.** Close its window and any black console window. If you can't find it, restart the laptop.

**Step 3: Delete the program folders.**
1. Delete the `mmb-maint` folder wherever you unzipped it. It holds the built program in `dist`, the private `.venv` folder, and the source code.
2. Delete any loose copies of old program files, such as `Maj-Management-CMMS-Alpha-0.05.exe` or `MMBMaint-Alpha-0.04.exe`, from Desktop or Downloads.
3. Keep the zip files in Downloads. You'll need the one for the version you're installing.

**Step 4: Remove the data (only for a truly fresh start).**
- If you want a **clean install with pilot data and no old records**, delete `%LOCALAPPDATA%\MMB Maint`. Do this only after your backup in Step 1 is saved.
- If you plan to **restore the old data later**, leave `%LOCALAPPDATA%\MMB Maint` in place. Note that a clean install will reuse it if it's still there, including its records and sign-ins.

**Step 5: Python stays installed.** You don't need to remove it.

Now follow **Part 1** above.

---

## Upgrade from 1.03 to 1.04 (keep your data, no reinstall)

You don't need to uninstall. Your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 1.04.zip** to a new folder and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-1.04.exe`.
4. **Start it.** Double-click the new file. Version 1.04 changes no database tables.

New in 1.04:
- **Export to edit.** Managers and administrators can export the current vendors, assets, PM schedules or parts for a property, as CSV or Excel (.xlsx). Excel files include a "How to fill this in" sheet.
- **Re-import by ID.** Each exported row has an `id` column. Change anything in the spreadsheet and import it again: records are updated by ID, so renamed records are updated, not copied. A row with a blank ID is added as a new record.
- **Clearing a value.** A blank cell keeps the current value. To empty a field on an existing record, type `[clear]` in that cell.
- Excel (.xlsx) files can be imported as well as CSV files.
- No database changes from 1.03.

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 1.03 program file.

## Upgrade from 1.02 to 1.03 (keep your data, no reinstall)

You don't need to uninstall. Your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 1.03.zip** to a new folder and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-1.03.exe`.
4. **Start it.** Double-click the new file. Version 1.03 changes no database tables.

New in 1.03:
- **Import from spreadsheets.** Managers and administrators can load vendors, assets, PM schedules and parts from CSV files. Open **Import from spreadsheets** in the side menu. Download a template, read the plain-language "How to fill this in" page, upload your file, and check the report. Nothing is saved until every row passes. Import assets before PM schedules.
- Re-importing updates matching records (same vendor name, same asset in the same place, same PM name for the same asset, same part number). It does not create duplicates. Blank cells never erase data.
- No database changes from 1.02.

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 1.02 program file.

## Upgrade from 1.01 to 1.02 (keep your data, no reinstall)

You don't need to uninstall. Your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 1.02.zip** to a new folder and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-1.02.exe`.
4. **Start it.** Double-click the new file. Version 1.02 changes no database tables.

New in 1.02:
- Asset, unit and recurring maintenance pages are organized in tabs. Each tab shows its count, such as "Work orders 4," and the page address keeps the open tab. Asset and unit headers show open work at a glance.
- Company colors: dark green for headers, buttons and the open tab; lime for the active menu item, the active tab underline and table row highlights; light grey for table headers and card edges.
- No database changes from 1.01.

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 1.01 program file.

## Upgrade from 0.21 to 1.01 (keep your data, no reinstall)

You don't need to uninstall. Your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 1.01.zip** to a new folder and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-1.01.exe`.
4. **Start it.** Double-click the new file. Version 1.01 changes no database tables.
5. **Check.** Open **Home**. The three counts should be at the top. On a phone, the bottom bar should show Home, Work orders, Scan, Search and More.

New in 1.01:
- Six main menu items; everything else is under More. The location tree is on the Locations page, not in the menu.
- Home shows Emergencies, Past due and Due this week, with a Needs attention list.
- Quick filters on Work orders, and a four-step new work order form.
- Owner summary under More > Reports, with Print or save as PDF.
- "Recurring maintenance" and "Dropdown choices" replace "PM schedules" and "Lists".

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 0.21 program file.

## Upgrade from 0.20 to 0.21 (keep your data, no reinstall)

You don't need to uninstall. Your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 0.21.zip** to a new folder and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-0.21.exe`.
4. **Start it.** Double-click the new file. Version 0.21 changes no database tables.
5. **Check.** In the side menu, the icons for Requests, Locations, Reports and Admin line up on the left, with their triangles to the right.

New in 0.21: the side menu's icons line up on the left, with the triangles after them.

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 0.20 program file.

## Upgrade from 0.19 to 0.20 (keep your data, no reinstall)

You don't need to uninstall. Your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 0.20.zip** to a new folder and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-0.20.exe`.
4. **Start it.** Double-click the new file. Version 0.20 changes no database tables.
5. **Check.** The side menu options have grey icons beside them.

New in 0.20: grey icons beside the side menu options.

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 0.19 program file.

## Upgrade from 0.18 to 0.19 (keep your data, no reinstall)

You don't need to uninstall. Your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 0.19.zip** to a new folder and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-0.19.exe`.
4. **Start it.** Double-click the new file. Version 0.19 changes no database tables.
5. **Check.** In the side menu, open **Locations** and expand Floor 2. Elevator Lobby/Hallway and Trash Chute should have arrows, like the units, and the hallway asset should show beneath the lobby.

New in 0.19: the side menu's Locations tree shows common rooms on a floor as expandable items, like units.

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 0.18 program file.

## Upgrade from 0.17 to 0.18 (keep your data, no reinstall)

You don't need to uninstall. Your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 0.18.zip** to a new folder and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-0.18.exe`.
4. **Start it.** Double-click the new file. Version 0.18 changes no database tables.
5. **Check.** Open **Locations**. On Floor 2, Elevator Lobby/Hallway and Trash Chute should appear with the units, each with its counts.

New in 0.18: common rooms on a floor are listed with the units in the Locations tree, with their open work and asset counts.

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 0.17 program file.

## Upgrade from 0.16 to 0.17 (keep your data, no reinstall)

You don't need to uninstall. Your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place, such as a USB drive or a second folder.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 0.17.zip** to a new folder, open it, and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-0.17.exe`.
4. **Start it.** Double-click the new file. Version 0.17 changes no database tables, so the data is used as it is.
5. **Check.** Open **Checklists** from the menu. Open a work order with a checklist and tick one item in the Checklist tab.

New in 0.17:
- Checklists opens as a list, with a search box. Each checklist's items are separate rows that can be added, edited, moved and removed.
- Each checklist item on a work order has a Done checkbox.

The one-time data changes are separate and optional. `scripts/ranstead_data_changes.py` (HVAC names, dishwashers and washer/dryers) and the new `scripts/ranstead_floor_locations.py` (Elevator Lobby/Hallway and Trash Chute locations) each have a `--dry-run` option. Run it first, as described at the top of each file, with the program closed.

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 0.16 program file.

## Upgrade from 0.15 to 0.16 (keep your data, no reinstall)

You don't need to uninstall. The program is one file, and your records, photos and sign-ins are kept in `%LOCALAPPDATA%\MMB Maint`, separate from the program. Upgrading means replacing the program file and starting it.

1. **Back up.** Close the program, then copy the whole `%LOCALAPPDATA%\MMB Maint` folder to a safe place, such as a USB drive or a second folder.
2. **Close the program.** Close its window, and if it's still running, end it in Task Manager as described in **Uninstall the current version**.
3. **Build the new program.** Unzip **Maj Management CMMS Alpha 0.16.zip** to a new folder, open it, and run `windows\build_windows.bat` as in Part 1. It makes `dist\Maj-Management-CMMS-Alpha-0.16.exe`.
4. **Start it.** Double-click the new file. The first start upgrades the database by itself: it adds the tables for assets linked to work orders and PM schedules, and fills them from the single asset each record had before. Nothing is removed.
5. **Check.** Open a work order and a PM schedule that had an asset. Both should still show it, under Assets. Open **Checklists** from the menu.

New in 0.16:
- A Checklists page in the menu. Checklists can be added to work orders and PM schedules after they're created, and a PM schedule's checklist is copied onto each work order it creates.
- Several assets per work order and PM schedule, and the assets sit under their place in the Locations tree.
- A search box on the Assets and Inventory lists, and type-ahead in the header search after three characters.
- Next run date editable on PM schedules, inline and in bulk; a search box on PM schedules.

The one-time data changes in `scripts/ranstead_data_changes.py` (HVAC names, dishwashers and washer/dryers) are separate and optional. Run them after step 4 with `--dry-run` first, as described at the top of that file.

If something goes wrong, close the program and copy the backup folder back over `%LOCALAPPDATA%\MMB Maint`. Then run the 0.15 program file.

## Upgrade from 0.14 to 0.15

Your data is kept. Version 0.15 changes no database tables. Back up first, as in **Uninstall the current version**.

New in 0.15: the PM schedules list has a search box (by schedule, location, unit or asset), and the Next run date can be changed in each row and in bulk for the ticked rows.

## Upgrade from 0.13 to 0.14

Your data is kept. Version 0.14 changes no database tables. Back up first, as in **Uninstall the current version**.

New in 0.14: the side menu is regrouped (Requests with Review queue, Reports, Admin), Scan a code is labelled Scan Barcode, and the current page is highlighted in the menu.

## Upgrade from 0.12 to 0.13

Your data is kept. Version 0.13 adds one table (`list_views`, which remembers each person's column choices), created on first start. No existing data changes. Back up first, as in **Uninstall the current version**.

New in 0.13: work order details are split into tabs; every list screen can show or hide columns and sort by column header; the work order, PM schedule, unit, asset, vendor, inventory and tenant charge lists accept inline and bulk edits; and phone access over the local network is available as an opt-in (see [docs/PHONE_ACCESS.md](docs/PHONE_ACCESS.md)).

## Upgrade from 0.11 to 0.12

Your data is kept. Version 0.12 adds one column (stock place on work order parts) and creates no new tables, so existing data is untouched. Back up first, as in **Uninstall the current version**.

---

## Upgrade from 0.10 to 0.11

Your data is kept. Version 0.11 adds three new tables (codes, inventory items and inventory stock places). They're created automatically on the first start, and nothing existing changes. Back up first, as in **Uninstall the current version**, then follow the steps below.

---

## Upgrade from 0.09 to 0.10

Your data is kept. Version 0.10 has no code or database changes, so this is a program swap only.

---

## Upgrade from 0.08 to 0.09

Your data is kept. Version 0.09 has no code or database changes, so this is a program swap only, the same as the steps below for 0.06 to 0.07.

---

## Upgrade from 0.07 to 0.08

Your data is kept. Version 0.08 has no database changes, so this is a program swap only, the same as the steps below for 0.06 to 0.07.

---

## Upgrade from 0.06 to 0.07

Your data is kept. Version 0.07 has no database changes, so this is a program swap only. Take about 10 minutes.

1. Back up your data: follow Step 1 of **Uninstall the current version** and name the copy `MMB Maint backup 0.06`.
2. Close the 0.06 program.
3. Replace the `mmb-maint` folder with the 0.07 folder, then follow the build steps in **Part 1**, Step 3 onward.
4. Start the new `Maj-Management-CMMS-Alpha-0.17.exe` and sign in as usual. Your passwords, roles and records carry over.

To go back, repeat these steps with the 0.06 folder.

---

## Upgrade from 0.05 to 0.06

Your data is kept. You're replacing the program, and the new version updates the data on its first start. Take about 15 minutes.

**Step 1: Back up your data.** Follow Step 1 of **Uninstall the current version**, and name the copy `MMB Maint backup 0.05`.

**Step 2: Close the old program.** Close its window and any black console window.

**Step 3: Unzip the new version.**
1. Go to Downloads and find **Maj Management CMMS Alpha 0.10.zip**.
2. Right-click it and choose **Extract All**. Choose your **Desktop**, and click **Extract**.
3. You now have a folder called `mmb-maint` on your Desktop. If you still have an older `mmb-maint` folder there, rename it to `mmb-maint 0.05` first, so the two don't mix.

**Step 4: Build the new program.**
1. Open the new `mmb-maint` folder. Click the address bar at the top, type `cmd`, and press **Enter**.
2. Type `windows\build_windows.bat` and press **Enter**.
3. Wait until you see `Built:` followed by a path ending in `Maj-Management-CMMS-Alpha-1.01.exe`. This takes 1 to 3 minutes.

**Step 5: Start the new program.**
1. In `mmb-maint`, open the `dist` folder and double-click **Maj-Management-CMMS-Alpha-1.01.exe**.
2. Your browser opens to the sign-in page. If it doesn't, open a browser and go to `http://127.0.0.1:5000/login`.
3. Set up sign-in as in Part 1, Step 4. Then check that you see your work orders and locations.

**Step 6: Clean up when you're satisfied.**
- Delete the old `Maj-Management-CMMS-Alpha-0.05.exe`, and the `mmb-maint 0.05` folder if you kept it.
- **Keep** `%LOCALAPPDATA%\MMB Maint` and your backup. Those are your data.

**If you're still on 0.04 or earlier:** also do the one-time **Apply layout** step. Go to **Locations**, under **Ranstead layout** click **Apply layout to Main building**, then **OK**. Do this only once.

---

## Go back to 0.05

Keep the 0.05 zip (**Maj Management CMMS Alpha 0.05.zip**) and use it if 0.06 doesn't suit you. The 0.05 program opens the data that 0.06 saved, so you don't lose work. Keep in mind:

- 0.05 has **no sign-in**. It opens as the first administrator, and the passwords you set in 0.06 are ignored.
- Work orders and requests you made in 0.06 stay. Their numbers look like `RANS-WO-000001`.
- Business units, property codes, and per-property roles you set in 0.06 are kept in the data but not used by 0.05.

**Steps**
1. Back up your data first (Step 1 of **Uninstall the current version**). Name it `MMB Maint backup 0.06`.
2. Close the 0.06 program.
3. Rename the `mmb-maint` folder you're using for 0.06 to `mmb-maint 0.06`, so the 0.05 folder can take its name.
4. Unzip **Maj Management CMMS Alpha 0.05.zip** to your Desktop and rename the new folder to `mmb-maint` if it isn't already named that.
5. In `mmb-maint`, click the address bar, type `cmd`, press **Enter**, and type `windows\build_windows.bat`.
6. When it's built, double-click `dist\Maj-Management-CMMS-Alpha-0.05.exe`.

To return to 0.06 later, repeat **Upgrade from 0.05 to 0.06** with the `mmb-maint 0.06` folder.

---

## Starting completely over

Use this to reset to fresh pilot data (for example, after testing). It removes all records and sign-ins.

1. Close the program.
2. Copy `%LOCALAPPDATA%\MMB Maint` somewhere safe if you want a backup.
3. Delete `%LOCALAPPDATA%\MMB Maint`.
4. Run the program again. It loads the pilot data as on a first run, and sign-in is set up again from **/login**.

---

## Preventive maintenance (automatic)

The program creates preventive maintenance work orders for you:

- **When it starts**, it checks for due schedules. If it was closed for a few days, it catches up.
- **Every midnight** (Philadelphia time) while the window is open, it checks again.
- You can also press **Create due work orders now** on the **PM schedules** page at any time.

Running it more than once is harmless. Work orders are never duplicated, and disabled or out-of-season schedules are skipped. The program has to be open at midnight for the midnight run. If it isn't, the next time you open it, the missed days are caught up.

## Part 2: Run from source (for development, or phone access)

Use this to change code, run the tests, or reach the app from a phone on the same Wi-Fi. You need Python 3.10 or newer.

```bash
cd mmb-maint
python -m venv .venv
# Windows:       .venv\Scripts\activate
# macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
export FLASK_APP=app                 # Windows PowerShell: $env:FLASK_APP="app"
flask seed --reset                   # creates the database and pilot data (wipes any existing data)
flask --app app run --host 0.0.0.0   # no --debug when others can reach it
```

Open http://127.0.0.1:5000 on this computer. To use a phone on the same Wi-Fi, open `http://<this computer's address>:5000`. On Windows, find the address with `ipconfig`.

Run the tests with:

```bash
pytest -q
```

---

## Using the app

The menu on the left lists everything. Use the ☰ button at the top left to hide or show it. On a phone, the menu slides over the page.

| Where | What it's for |
|---|---|
| **Dashboard** | Your overdue, due-this-week, and recently completed work, plus expiring warranties, certificates, and insurance |
| **Search** (top bar) | Find anything by keyword: units, assets, serial numbers, work order numbers, people |
| **Work orders** | Create, assign, code, complete, and export (Excel) work orders. Photos, documents, time (Start/End timer or typed hours), and costs attach here |
| **Locations** | The property → building → floor → unit → room tree. Open any place to see its equipment, work orders, PM schedules, and costs |
| **Units** | Occupancy for each unit: Leased, Vacant, Notice given, Make-ready, Offline |
| **Assets** | Equipment at any level, with warranty, certificate, and inspection dates |
| **Costs** (managers) | Labor, vendor, and miscellaneous costs for last month, last year, year to date, a date range, or all time |
| **Requests** (managers) | New requests from the public form. Accept to create a work order, or reject with a reason |
| **PM schedules** (managers) | Every schedule across your properties, with interval, last run, and next run. Enable or disable, and set seasons |
| **Vendors** (managers) | Contractors, with license and insurance expiry dates, work history, and costs |
| **Lists**, **Users** (administrators) | Editable lists, people, roles, workgroups, and hourly rates |

### Editing and deleting places and records

- **Edit:** Every place (property, building, floor, unit, room) has an **Edit** card on its page. Assets, vendors, and PM schedules are edited on their own pages. Renaming a unit or room does not change its history.
- **Move:** A unit can be moved to another floor, and a room to another floor or unit. Equipment and work orders inside it move with it.
- **Delete:** Each record has a **Delete** button. Nothing refers to it, so it is archived: it leaves the day-to-day screens and stays on the **Archive** page (administrators) with its field values and attached file list. Its field-by-field history is on the **Audit log** page. If something still uses it (work orders, equipment, rooms, or a unit under a floor), it is **deactivated** instead, with a message saying why. Deactivated places are hidden from lists and the tree, and listed under **Deactivated** on the Locations page, where you can reopen one and tick **Active** to bring it back.
- **Work orders are cancelled, not deleted.** People are deactivated, not deleted, so their history and costs stay.
- **Ranstead layout:** On the Locations page, administrators can apply the Ranstead layout to Main building. It renames the property to The Ranstead, renumbers the units to the layout above in order (existing units keep their history, equipment, and occupancy), and keeps only the nine Floor 1 rooms. Other rooms are deleted, or deactivated if they are in use. The action stops, changing nothing, if the building doesn't have 84 units.

### Time and costs

- **Start and End:** On a work order, press **Start** when you begin and **End** when you finish. Hours are worked out for you. You can run one timer at a time.
- **Typed hours:** Add time as decimal hours, such as `1.5` or `0.25` (15 minutes).
- **Labor cost** is hours multiplied by the person's hourly rate at the time they logged the work.
- **Vendor invoices and miscellaneous costs** are added on the work order (managers).
- Costs roll up to every place above the work order, so a floor shows the costs of all its units and rooms.

### The public request form

Tenants and staff use **http://127.0.0.1:5000/request**. No sign-in is needed. The requester picks the place from the location tree, describes the problem, and gets an email with a request number. A manager then accepts it (creating a work order) or rejects it with a reason, and the requester is emailed either way.

### Email

Without configuration, emails are saved as files in the `outbox` folder, which is handy for testing. To send real email, set these before starting the app:

- `MMB_SMTP_HOST` (for Microsoft 365, usually `smtp.office365.com`)
- `MMB_SMTP_PORT` (usually 587)
- `MMB_SMTP_USER` and `MMB_SMTP_PASSWORD`
- `MMB_SMTP_FROM`, for example `Maj Management <maintenance@yourdomain.com>`

Microsoft 365 may need SMTP authentication turned on for the sending account. Check with your administrator.

### Emergency alerts and on-call

An **Emergency** request is emailed to the on-call inbox the moment it is submitted, and it is listed first in the requests queue. Set these before starting the app:

- `MMB_ONCALL_EMAIL`: the on-call person's email address
- `MMB_ONCALL_TEXT_GATEWAY` (optional): the carrier's email-to-text address for the on-call phone, for example `5551234567@vtext.com`. Text messages go through the carrier, so no SMS service is needed.

Keep phone numbers in these settings. They are not shown in the app. If neither is set, the request says so on its record and no alert is sent.

---

## Signing in and roles (new in 0.06)

On first start, open **http://127.0.0.1:5000/login** from the same computer. Choose the person who signs in first (usually the site administrator), give them a sign-in name and a password of at least 8 characters, and sign in. Then add everyone else's sign-in from **Users**. Sign-in from another computer is only possible once someone has set up a password.

Roles are set per person and can be narrowed per property. On **Users**, pick the properties a person can see, then set their role at each one. "Same as above" uses the role set for the person. Administrators can see and change everything.

## Properties, business units, and property request links (new in 0.06)

- Each property has a short **code** (for example RANS). Record numbers use it, such as RANS-WO-000001 and RANS-RQ-000001. A code is set when the property is added, or made from its name if you leave it blank.
- **Business units** group properties for reporting and access. Set them on the **Business units** page. A property may belong to one, or none.
- Each property has its own request form at **/request/CODE**, for example http://127.0.0.1:5000/request/RANS. It lists only that property's places. Use it for a property's own link or QR code. The general form at /request still lists every property.
- Vendors can be linked to the properties that use them. With none selected, a vendor is available everywhere.

## Scanning codes and spare parts inventory (new in 0.11)

**Scan a code.** Open **Scan a code** from the menu. Use the camera to read a barcode or QR code, or type or paste the code. On a laptop the camera works on this computer's own address (`127.0.0.1`). Phones can't use the camera on the local network yet.

- If the code belongs to a record, the record opens.
- If it doesn't, choose a record that already exists and link the code to it, or create a new asset, room or inventory item with the code attached.
- Any asset, room, unit, work order or inventory item can have many codes. Open the record, find **Barcodes and QR codes**, and add or remove codes there. Each code belongs to one record only.
- Managers and administrators can link and create. Viewers can look codes up.

**Track spare parts.** Open **Inventory**. Each part has a name, an item number and a description. It can be kept in any number of places. Each place has a room or area, a row, a bin, a quantity and a unit price. Changing a quantity needs a reason, and quantities can't go below zero. Removing a place that still holds stock is refused.

---

## Known limits in Alpha 0.11

- **Sign-in is password-only.** There is no Microsoft 365 sign-in yet, and no password reset. An administrator sets new passwords from Users. Keep the app on a trusted network.
- **Local only.** The request form and the app aren't reachable from the internet until hosting is set up.
- **Time entries can't be edited or deleted yet.** Ask the developer if one is wrong.
- **Vendor costs are entered per invoice.** There is no standing vendor rate yet.
- **Tenant charges are status tracking only.** Nothing is billed or posted to AppFolio.
- **Inventory has no purchasing.** Stock is counted by place with reasons, but there are no purchase orders, reorder emails, or receiving.
- **Scanning**: camera scanning uses the browser's built-in barcode reader (Chrome and Edge), and typed entry works everywhere. Phones can't use the camera until hosting with HTTPS.
- **No CSV import, PDF reports, charts, or AppFolio sync.** They're planned for later releases.
- **Placeholder data.** Users, rates, and equipment are placeholders until replaced. The unit and room layout follows the Ranstead layout in `app/layout.py`.

---

## Where things live

| Path | Purpose |
|---|---|
| `app/version.py` | Release version (1.01) |
| `app/models.py` | Database tables |
| `app/services.py` | Business rules: visibility, completion, PM, requests, timers, costs, audit trail |
| `app/costs.py` | Cost periods and roll-ups |
| `app/scheduler.py` | The daily preventive maintenance run and its building time zone |
| `app/routes.py` | Screens and forms |
| `app/notify.py` | Email to requesters |
| `app/defaults.py` | Starting values for editable lists |
| `app/seed.py` | Pilot data |
| `app/templates/` | Screens |
| `windows/` | Windows launcher and build script |
| `tests/` | Automated tests |
| `CHANGELOG.md` | What changed in each release |

## Using the app from a phone

Phones can reach the app in two ways: on the same Wi-Fi (quick test, opt-in with a switch file), or
through Tailscale from any network (secure address, so phone barcode scanning works). See
[docs/PHONE_ACCESS.md](docs/PHONE_ACCESS.md).

## Moving to hosting later

- Set `DATABASE_URL` to an Azure Database for PostgreSQL connection string and install `psycopg`. The table definitions are the same.
- Move the `uploads` folder to Azure Blob Storage. Documents already store a reference, not a file path.
- Add Alembic migrations before the first change to a live database. For now, new columns are added automatically at startup.
- Add Microsoft Entra ID sign-in. Users already have a field for the link.
- Set `MMB_SECRET_KEY` to a long random value on any shared server.
- **Daily PM on a server:** the hosting platform must run `flask --app app generate-pm` every day at midnight, in the building's time zone. Set `MMB_TIMEZONE=America/New_York` on the server so "today" and midnight are Philadelphia's, whatever the server's own clock. Run it as a single job, not on every web instance. The job is safe to repeat, and it locks the schedule rows on PostgreSQL so two runs at once can't both create the same work order.
- The laptop program also runs this job at startup and at midnight. On a server, leave that to the platform scheduler so it runs once.
