# Changelog

## Maj Management CMMS Alpha 1.12

- Removed a personal name from the demo data, sign-in examples and documents. The demo administrator is now "Site Administrator" and the example sign-in is `siteadmin`.

## Maj Management CMMS Alpha 1.11

- Inner display of iPhone Duo (about 600 to 800 px wide): the side menu stays beside the page as a narrow column, and the ☰ button still hides it.
- Phones keep the slide-over menu, which now opens below 600 px instead of below 800 px.

## Maj Management CMMS Alpha 1.10

- Installable web app: add it to the home screen from Safari on iPhone (including the Duo) and it opens full screen with its own icon. Includes a web app manifest, home-screen icons and the Apple home-screen settings. No App Store or Mac needed.

## Maj Management CMMS Alpha 1.09

- Phone layout for iPhones: no sideways scrolling on the top bar and wide tables, search fills the top row, and the top bar and menu clear the notch and home indicator.
- Larger tap targets for the top bar links and the collapsible headings; the menu's shadow no longer shows when it's closed.

## Maj Management CMMS Alpha 1.08

- Deployment guide rewritten for the proof of concept: CloudFront with HTTPS in front of an EC2 server with an Elastic IP (docs/AWS_DEPLOYMENT.md). The Lightsail version is in the 1.07 release.

## Maj Management CMMS Alpha 1.07

- Setup code route on an empty database: the first sign-in page asks for your name and creates the first administrator. Before, it listed people to choose from and had no one to pick.
- Deployment guide for hosting on AWS Lightsail (docs/AWS_DEPLOYMENT.md).

## Maj Management CMMS Alpha 1.06

- Hosted installs (MMB_HOSTED=1) no longer block the first sign-in. Set MMB_SETUP_CODE (at least 16 characters) on the server and the first sign-in page asks for it; setup closes once any password exists. Wrong codes are rate-limited like sign-in attempts.
- Without MMB_SETUP_CODE on a hosted install, the first administrator is created on the server with `flask --app app set-sign-in`.
- Local installs are unchanged: first sign-in is still set up only from the computer the app runs on.
- No Microsoft sign-in is included in this build.

## Maj Management CMMS Alpha 1.05

- New report builder (Reports in the side menu, under Report builder). Anyone signed in can build, run, copy, print and export reports. Only the owner can change or delete a report.
- Sources: work orders, assets and PM compliance. Cost fields are shown to managers and administrators only.
- Layout: columns, up to three group levels with totals, sort within groups, filters, "show only groups where" conditions, and one chart (bar, line or pie). Drag fields into place, or use the buttons.
- Questions asked when a report runs: text, number, yes or no, date, date range (with quick choices such as Last 30 days, computed from the day the report runs), and pick one or several from a list. Each person's last answers are kept for them unless a question always asks.
- Formulas: an expression language written for the app (fields, arithmetic, comparisons, if, dates and text functions). Shared formulas such as "On time" are kept in one list; managers and administrators change them there, and every report that uses them picks up the change.
- Output: on screen, Excel (with a chart-data sheet), CSV (detail rows), and print or save as PDF from the browser.
- Limits: 20,000 rows on screen, 100,000 in exports, and a 20-second cutoff with a plain message.
- New tables for saved reports, remembered answers and shared formulas, created on first start. No changes to existing data.

## Maj Management CMMS Alpha 1.04

- Export current vendors, assets, PM schedules or parts for a property, as CSV or Excel (.xlsx). Excel exports include a "How to fill this in" sheet.
- Each exported row carries its record ID. Re-importing a file updates those exact records, including renamed ones. Blank IDs add new records. Unknown IDs are refused with a plain message.
- Type [clear] in a cell to empty a field on an existing record. Blank cells keep the current value.
- Excel (.xlsx) files can be imported as well as CSV.
- No database changes from 1.03.

## Maj Management CMMS Alpha 1.03

- Import from spreadsheets for vendors, assets, PM schedules and parts. Managers and administrators can download a template, read a plain-language guide to each column, upload a CSV, and review a check report before anything is saved.
- Re-importing updates matching records instead of creating duplicates. Blank cells never erase data.
- Import is in the side menu for managers and administrators.
- No database changes from 1.02.

## Maj Management CMMS Alpha 1.02

- Asset, unit and recurring maintenance pages are organized in tabs. Each tab shows its count, and the page address keeps the open tab. Asset and unit headers show open work, inspection and warranty dates.
- Company colors applied: dark green for headers, buttons and the open tab; lime for the active menu item, the active tab underline and table row highlights; light grey for table headers and card edges.
- No database changes from 1.01.

## Maj Management CMMS Alpha 1.01

Review branch alpha-1.01. This release reworks the navigation and the home screen to be easier for people who don't use computers every day.

- Side menu has six main items: Home, Work orders, Locations, Assets, Recurring maintenance, and Checklists. Everything else is under More (Requests, Units, Inventory, Vendors, Scan Barcode, Reports, Admin).
- The location tree is no longer in the side menu. The Locations page keeps the full tree, and assets show under the unit, room or floor they sit in.
- On a phone, a bottom bar gives quick access to Home, Work orders, Scan, Search and More.
- Home has three large counts (Emergencies, Past due, Due this week), each one a button to the matching list. A Needs attention list follows. Everything else sits under See everything.
- A new building gets a short "Set up your building" checklist on Home until its places, units, equipment and recurring maintenance are in.
- Work orders has quick filter buttons: All open, Emergency, High, Past due and Completed.
- The new work order form is four steps: what the problem is, where it is, how urgent it is, and who should do it. Type of work, requester, checklist, safety and permit fields are under More details.
- Owner summary (More > Reports): for one month, the jobs finished, how many finished on time, average days to finish, costs by unit, and certificates or inspections that have expired or are due soon. Use Print or save as PDF. Labor is not included yet; only parts and vendor costs are.
- Plain labels: "PM schedules" is now "Recurring maintenance", and "Lists" is now "Dropdown choices".
- No database changes from 0.21.

## Maj Management CMMS Alpha 0.21

- In the side menu, the icons for Requests, Locations, Reports and Admin sit left of their triangles, so the icons line up down the left edge. The triangles for the Locations tree are drawn the same way.
- No database changes from 0.20.

## Maj Management CMMS Alpha 0.20

- Side menu options have grey icons beside their names. The icons are decorative; the names are unchanged.
- No database changes from 0.19.

## Maj Management CMMS Alpha 0.19

- The side menu's Locations tree shows common rooms on a floor (such as Elevator Lobby/Hallway) as expandable items, like units, with their assets beneath them.
- No database changes from 0.18.

## Maj Management CMMS Alpha 0.18

- Locations tree: common rooms on a floor (such as Elevator Lobby/Hallway and Trash Chute) are listed with the units, each with its open work and asset counts, instead of as a plain list.
- No database changes from 0.17.

## Maj Management CMMS Alpha 0.17

- Checklists opens a list view like Assets, with a search box. Each checklist has a detail page where its items are separate rows: add, edit the text, move up or down, and remove.
- On a work order's Checklist tab, each item has a Done checkbox. A work order cannot be completed until every item is ticked.
- Data scripts: `scripts/ranstead_data_changes.py` uses the Windows program's data folder by default and stops with a message if it finds no units. New `scripts/ranstead_floor_locations.py` creates an Elevator Lobby/Hallway location on floors 2 to 12 and moves the Hallway HVAC unit assets into it, and replaces the Trash chute assets with a Trash Chute location on each floor. Both have a `--dry-run` option.
- The Windows build script names the program file with this version.
- No database changes from 0.16.

## Maj Management CMMS Alpha 0.16

- Checklists page in the menu. Checklists can be edited, taken out of use, and added. A checklist can be added to a work order that has none, and a PM schedule's checklist can be set after the schedule is created. A schedule's checklist is copied onto each work order it creates.
- Work orders and PM schedules can have several assets. The assets sit under their place (room, unit, floor or building) in the Locations tree. The asset page lists every work order and schedule it is on.
- Search box on the Assets and Inventory lists.
- Type-ahead in the header search: from 3 characters, up to 10 matches, then a View all link.
- Asset type "W/D Combined" added. Washer/Dryer assets use it.
- Database: migration 2 (automatic on first start) creates the link tables for several assets and fills them from the single asset each record had.

## Maj Management CMMS Alpha 0.15

- PM schedules list has a search box above the table. It matches the schedule name and description, and the location name, unit number and asset name. The search is kept when you sort or change pages.
- Next run date can be changed in each row of the PM schedules list, and in bulk for the ticked rows. Bad dates are refused with a message; the other rows still save.
- No database changes from 0.14.

## Maj Management CMMS Alpha 0.14

- Side menu regrouped in this order: Dashboard, Requests (with Review queue beneath), Work orders, Locations, Assets, Units, Inventory, PM schedules, Vendors, Scan Barcode, Reports (Costs, Tenant charges, Response times), Admin (Users, Archive, Business units, Audit log, Lists).
- "Scan a code" is labelled "Scan Barcode" in the menu. The page title is unchanged.
- The current page is highlighted in the menu, and its group opens. On Locations, the place you are viewing is highlighted in the tree.
- No database changes from 0.13.

## Maj Management CMMS Alpha 0.13

- Work order details are split into tabs: Details, Checklist, Time, Parts, Vendor invoices, Miscellaneous costs, and Photos and documents. Each tab has its own address, so saves return you to the same tab.
- Every list screen can choose which columns it shows (the Columns picker). The choice is saved for each person on the server, not in the browser.
- Every list screen sorts by its column headings. Sort order is kept when you move between pages.
- Inline and bulk edits, saved with one "Save changes" button: work orders (status, priority, due date, and closing with work done text), PM schedules (frequency, priority, enabled), units (occupancy), assets (warranty and inspection dates), vendors (status and dates), inventory (minimum quantity), and tenant charges (billing status).
- Closing work orders from the list follows the detail page rules. Any work order that is missing a checklist result or failure coding is left as it was and reported.
- Requests, users, the archive and the audit log are sortable and configurable but not editable here, since their changes have their own workflows.
- Phone access on the local network is available as an opt-in: create an empty `phone-access.txt` file in the data folder. The first sign-in is always set up on the computer. See docs/PHONE_ACCESS.md, which also covers Tailscale for access from any network.
- New table: `list_views`. Created on first start. No existing data changes.

## Maj Management CMMS Alpha 0.12

- A scanned code can start a new work order. The code is linked to it when it's saved.
- Parts used on a work order can be taken from an inventory place. That place's quantity goes down, and it goes back up if the part is removed. Both are recorded in the audit log.
- Low stock filter on Inventory: parts at or below their minimum.
- Labels: generate a new code for any record, then print labels with a QR code or a Code 128 barcode and the record's name.
- Hosted mode (MMB_HOSTED=1): refuses to start without a real secret key (32+ characters), uses secure cookies, expires sessions after 8 hours, trusts the reverse proxy's headers, and turns off first-run password setup. Local installs are unchanged.
- Sign-in lockout: 5 failed attempts for a sign-in name lock it for 15 minutes. The count is kept in memory and resets when the app restarts.
- Emergency sign-in command: `flask --app app set-sign-in <name>` creates or resets a local sign-in, with the password typed at a hidden prompt.
- Time entries can be changed or deleted by the person who logged them, or by a manager. Changing one recalculates its cost at the rate in force when it was logged.
- Adds segno and python-barcode for QR codes and barcodes.

## Maj Management CMMS Alpha 0.11

- Barcodes and QR codes. The **Scan a code** page reads codes with the camera (laptop, and phones once hosted over HTTPS) or from typed or pasted text.
- A scanned code opens its record. An unlinked code can be linked to an existing record, or used to create a new asset, room or inventory item.
- Any asset, room, unit, work order or inventory item can have many codes. Each code belongs to one record. Deleting a record removes its codes.
- Spare parts inventory. Each item has a name, item number and description, and can be kept in any number of places. Each place has a room or area, row, bin, quantity and unit price. Quantity changes need a reason and can't go below zero.
- New tables (codes, inventory items, inventory stock) are created on first start. No existing data changes.
- Work orders can be linked to a code but not created from a scan, since the app has no work order form yet.

## Maj Management CMMS Alpha 0.10

- Added docs/ENTRA_READINESS.md: the plan for hosted sign-in with Microsoft Entra ID. Planning only. No code or database changes.

## Maj Management CMMS Alpha 0.09

- Version bump only. No code or database changes from 0.08.

## Maj Management CMMS Alpha 0.08

- Phones and touch screens (800 px and narrower): text fields use 16 px text so iPhones don't zoom in, and fields, buttons and menu links are at least 44 px tall.
- Phones: the search box takes its own row under the logo, and form rows and filter bars stack into one column.
- Every table sits in a scrolling box, so a wide table scrolls inside its own box and the page doesn't scroll sideways.
- Desktop: on screens 1400 px and wider, the content is capped at 1400 px so lines stay readable.
- No database changes from 0.07.

## Maj Management CMMS Alpha 0.07

- Packaged program: emails the app would send are saved to an `outbox` folder in the data folder (`%LOCALAPPDATA%\MMB Maint`), instead of a temporary folder that was deleted on exit.
- Sign-in page no longer shows the staff menu, search box or menu button until someone is signed in.
- Packaged program: if a `test-data\mmb_maint.db` sits next to the program folder, the first start copies it (and its uploads) instead of loading the empty pilot setup.
- No database changes from 0.06.

## Maj Management CMMS Alpha 0.06

- Sign-in with a password for each person. First start is set up from the computer the app runs on. Pages need a sign-in except the request form and a property's request form.
- Roles can differ by property (Users page). Work orders, request decisions and costs check the role at that property.
- Multi-property foundation: property codes, business units (Portfolio), per-property record numbers (RANS-WO-000001), property link on every child record, history and archive, documents, and vendor links.
- Each property has its own request form at /request/CODE.
- Versioned data migrations (app/migrations.py) run at startup and record their version in the schema_version table.
- The development "Working as" switcher is off unless MMB_DEV_SWITCHER=1.
- Unit numbers sort numerically (201 before 1001). Each unit stores a sort key, filled in automatically when a unit is saved and backfilled for existing units at startup.
- Public requests for a unit are held in a review queue when the unit is vacant or the requester has no accepted earlier request for that unit. Common-area requests are not held.
- Emergency requests email the on-call inbox (and an optional email-to-text address) as soon as they are submitted, and are listed first in the requests queue.
- Response times screen: median hours to acknowledge, start and close, plus repeat repairs (same unit and asset within 30 days), by priority and by technician.
- Costs can be marked as charged to a tenant or lease, with status Not billed, Billed, Paid, or Disputed. A Tenant charges screen lists them with totals by status.
- Parts log on work orders (part, quantity, cost each). Parts roll into cost reports and into work order totals.
- Compliance dates: no built-in legal rules. The app shows the expiry dates you enter and the existing 60-day expiring list.

## Maj Management CMMS Alpha 0.05

- Renamed to Maj Management CMMS, with Maj Management branding and logo in the header.
- New colors: dark green toolbar, light grey side menu, white record pages, and dark green buttons and links.
- Audit log (administrators): field-level history, with who, when, and the old and new value.
- Archive (administrators): deleted records leave the day-to-day screens and are kept with their field values and attached file list.
- The data folder (`%LOCALAPPDATA%\MMB Maint`) and the MMB_ settings keep their names, so existing data and configuration still work.

## MMBMaint Alpha 0.04

- Edit every place (property, building, floor, unit, room) and rename it. Units and rooms can be moved to another floor or unit, and everything inside moves with them.
- Delete any record that nothing refers to. Records still in use are deactivated instead, with a message saying why. Work orders are cancelled, and people are deactivated. Deactivated places are listed on the Locations page, and deactivated assets can be shown on the Assets page.
- Change history: every create, change, and delete is recorded, with who, when, and the old and new values.
- Ranstead layout: Floors 2–7 have nine units (201–209 … 701–709), floors 8–12 have six (801–806 … 1201–1206), and Floor 1 has the nine rooms on the new list. Administrators apply it from the Locations page. Existing units keep their history, equipment, and occupancy. The property is renamed The Ranstead.
- The sidebar tree stays open down to the page you are on, and remembers the places you opened.
- Fixed: the sidebar showed "Unit Unit 201" for units.

## MMBMaint Alpha 0.03

- Preventive maintenance runs automatically in the Windows program: when it starts (catching up on missed days) and at every midnight while it's open.
- The same daily job is ready for a hosted server: `flask --app app generate-pm` at midnight.
- Midnight, "today", and timers use the building's time zone (MMB_TIMEZONE, default America/New_York), not the computer's.
- The daily run locks schedule rows on PostgreSQL, so overlapping runs can't create duplicate work orders.
- README rewritten for a clean install, upgrades, and starting over. Build script and package updated to 0.03.

Not yet: sign-in, text messages, CSV import, PDF reports and charts, inventory screens, AppFolio sync, hosted deployment, editing or deleting time entries.

## MMBMaint Alpha 0.02

- Navigation: menu down the left side, filling the screen height. Show or hide it with the ☰ button (desktop), or slide it over the page on phones.
- Locations: the menu's Locations tree opens list views at every level (property, building, floor, unit, room), with equipment, work orders, PM schedules and costs below each place.
- Lists are paginated, 50 per page, on work orders, units, assets, PM schedules, vendors, requests and location lists.
- PM schedules: a full list across every property you can see, with interval, last run and next run. Schedules can be enabled or disabled, and run year-round, by season, or in chosen months. Editable from the schedule page.
- Time: Start and End timer on each work order (one at a time per person), or time typed in as decimal hours (0.25 = 15 minutes). Several entries per work order.
- Costing: hourly rates per person (each entry keeps the rate in force when logged). Vendor invoices and miscellaneous costs on work orders. Costs roll up through property, building, floor, unit, room and asset.
- Cost reports: last month, last year, year to date, date range, or all time, with month-by-month snapshots and breakdowns by person, vendor, property and building. Costs are visible to administrators and managers; rates to administrators.
- Entity screens show work history and costs (vendors, people, units, assets, and every location level).
- Existing databases are upgraded on startup by adding new columns. Nothing is removed.

Not yet: sign-in, text messages, CSV import, PDF reports and charts, inventory screens, AppFolio sync, hosted deployment, editing or deleting time entries.

## MMBMaint Alpha 0.01

First alpha for the pilot building.

- Locations: property → building → floor → unit → room tree, with add forms at every level and a property-level security boundary.
- Work orders: classification, priority, status, three-part failure coding, assignment to people, workgroups, trades or vendors, time entries, and a full change history. Completed work needs a reason to change.
- Preventive maintenance: schedules that create work orders when due, with weekly checklists.
- Units and occupancy: Leased, Vacant, Notice given, Make-ready, Offline, recorded on each work order.
- Assets: equipment at any level, with warranty, certificate, and inspection dates.
- Photos and documents on every record, with phone camera capture and expiry dates.
- Service requests: no-login public form with the location picker. Staff accept (creating a work order) or reject with a required reason. Requesters are emailed.
- Global search across records, respecting each role's access.
- Vendors with license and insurance dates; editable lists; users, roles, and workgroups.
- Excel export of work orders.
- Windows one-file launcher.

Not yet: sign-in, text messages, CSV import, PDF reports and charts, inventory screens, AppFolio sync, and hosted deployment.
