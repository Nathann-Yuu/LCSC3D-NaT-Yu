<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/assets/branding/lcsc3d-logo-dark.svg">
    <img src="app/assets/branding/lcsc3d-logo.svg" width="360" alt="LCSC3D">
  </picture>
</p>

[简体中文](README.md) | **English**

# LCSC3D NaT Yu: Symbol Library and 3D Model Exporter

[![Release](docs/images/release-badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![Windows build](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml)
[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

> **Original Author and Project Origin**
>
> LCSC3D was originally created by [@Travelerrrrrr](https://github.com/Travelerrrrrr); the upstream repository is [Travelerrrrrr/LCSC3D](https://github.com/Travelerrrrrr/LCSC3D). This repository, [Nathann-Yuu/LCSC3D-NaT-Yu](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu), is a privately maintained derivative of the upstream project, not an official release by the original author. This fork is published as **LCSC3D NaT Yu** with independently incremented version numbers to avoid confusion with the original author's releases.
>
> Copyright in the upstream code, documentation and related resources remains with the original author and contributors. This fork retains the upstream [AGPL-3.0-or-later](LICENSE) license, copyright notices and [third-party notices](app/licenses/THIRD-PARTY.md); modifications are likewise provided under AGPL-3.0-or-later. When using, distributing or modifying this project, comply with the license requirements to make corresponding source available and preserve notices. For official releases or upstream support, please visit the upstream repository.

**A portable Windows tool for hardware and PCB design: find parts through LCSC or by C-number, preview 3D models, symbols, footprints, product photos and datasheets, and batch-export Altium Designer / KiCad libraries with 3D models plus STEP / OBJ / PDF files.**

Run `LCSC3D.exe` directly; no Python installation or target EDA installation is required. 3D models are attached to footprints by default: AD PcbLib and KiCad 9/10 footprints embed STEP models, while KiCad 8 uses portable external models.

**[Download for Windows](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LCSC3D.exe)** · [Full source package](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LCSC3D.zip) · [User guide (Chinese)](app/README.md) · [Report an issue](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)

## Fork upgrades and enhancements

This fork keeps the core capabilities of upstream LCSC3D while focusing on interface usability, part information completeness, previews, network reliability and resource use:

- **Cleaner, more flexible workspace**: The interface is reorganized with layered light cards and consistent controls; account sign-in uses a card with top tabs for WeChat QR, account password and SMS code, with QR refresh after expiry and native customer-code selection; the dark theme uses layered blue-gray surfaces; Settings is consolidated into four pages (Appearance & network, Logs & diagnostics, Help, About & support), and every change applies immediately with no Cancel or Save buttons; the first launch opens About & support automatically; consistent popup borders; a draggable workspace divider with double-click reset; separate **Load list / Clear input** controls with a taller input box and scrollable long lists; one combined **Download / Cancel** button; after hiding to the tray, left-click does not restore the window — double-click the icon or choose **Show main window** from the compact icon-bearing context menu; key order-list and order-detail columns are centered; the product-detail preview image rescales with the panel and in fullscreen.
- **More complete part metadata**: The download list automatically shows and fills model/title, brand, stock and USD price; missing catalog commerce data is filled from public storefront information, with automatic retry on transient TLS / network failures; failed lookups are reported clearly without silently overwriting existing values.
- **Stronger previews and datasheet workflow**: In-app QtPdf online datasheet preview with paging, fit-to-width, cursor / view-center anchored zoom, external open and save-to-export; automatic retry for transient PDF lookup/download failures and incomplete payloads; instant switching among 3D model, symbol, footprint, product photos and datasheet previews; the search-page detail image adapts to the panel width and fullscreen, while long descriptions and parameter tables wrap cleanly.
- **Reliable downloads and exports**: Cancelable storefront, PDF and model requests with stale-response filtering; AD / KiCad library merge, append and project-library import, keeping a copy of existing libraries or projects before modification; usable 2D footprints even when 3D models are unavailable; bounded diagnostic log packages that exclude login credentials.
- **Performance and resource use**: Local WebGL 3D rendering and direct official SVG previews; bounded datasheet and model caches under the app data folder to reduce repeat downloads; asynchronous metadata and preview workers keep the interface responsive.

## Interface preview

> Account and local path details in these screenshots have been masked.

<table>
  <tr>
    <td width="50%"><img src="docs/images/readme/workspace-3d.png" alt="3D model preview and download list"><br><b>Workspace and 3D model preview</b>: load parts in batches, manage the download list on the left and preview official 3D models on the right.</td>
    <td width="50%"><img src="docs/images/readme/datasheet-pdf.png" alt="In-app PDF datasheet preview"><br><b>In-app PDF datasheet preview</b>: page, zoom and fit to width without leaving the app.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/readme/store-favorites.png" alt="LCSC favorites with hover description preview"><br><b>Refined storefront UI and previews</b>: favorites, cart and search share clear tables with hover product summaries.</td>
    <td width="50%"><img src="docs/images/readme/store-cart.png" alt="Cart table with hover product summary"><br><b>Cart and hover details</b>: browse photos, part numbers, descriptions, unit price, stock and status on one screen and import checked parts to the download list.</td>
  </tr>
</table>

## Main features

### Part import and download list

- Enter C-numbers separated by newlines, spaces or commas, or import checked parts from search, favorites, cart and orders. Loading again appends new parts after deduplication while keeping existing parts, checks and results.
- Automatically query model/title, brand, stock and USD unit price. The download list supports checking, select all, invert, remove and preview.
- One combined **Download / Cancel** button shows per-part progress and results. Drag the workspace divider to resize it; double-click the center divider to restore the default ratio.
- Combine STEP, OBJ, PDF datasheets and AD / KiCad symbol and footprint library formats.

### LCSC storefront

Storefront pages cover **product search, categories and filters, favorites, cart and orders**, plus **importing parts into the download list**:

- **Search products**: search by C-number, MPN or keyword; classify and filter the already-fetched current page locally by category, brand and package with one-click reset, without loading storefront category trees, parameter facets or server-side filter options; if the storefront search endpoint requires extra verification, the app falls back to the official EDA component catalog while keeping local filters available, and product details still load original storefront photos; choose 10 / 20 / 50 results per page from the dropdown; keep selection across pages. The table matches Favorites and Cart with read-only unit price, stock and status columns; there are no quantity inputs or increment columns, and cart adds use each product's default minimum order quantity. The bottom action bar matches Favorites and Cart. Click rows directly or use Ctrl / Shift multi-selection; the first-column checkbox mirrors selection; numeric columns such as unit price, stock and status are centered. The right product details panel uses a photo on the left and description, brand, part number, package, category and available resources on the right; parameters appear in side-by-side attribute/value tables inside one shared frame with wrapping. Hovering a product summary shows a styled rounded card that shrinks to short content, caps at 520 px, wraps long text and grows in height. Across the four storefront tables, only the image column shows the product-image hover preview and only the summary column shows the summary card; the part-number column shows a Click to copy hint and a Part number copied bubble after clicking, without adding a bottom status message, and other columns have no hover tooltips. All storefront tables share the same header height, and selected rows use a soft muted lavender-gray highlight.
- **Favorites**: sign in with WeChat QR, your account password or an SMS code; accounts with multiple customer codes choose one in the native page, then read account favorites, search saved parts, add or remove favorites, and add selected parts to the download list or cart. The full-width table shares the cart design without a right preview panel: photos, centered part number, product summary, unit price, read-only stock and status; there is no quantity input or increment. Hover a thumbnail to preview the product image, hover the part-number column for Click to copy and click to copy, and click rows directly or use Ctrl / Shift multi-selection. The bottom action bar matches the cart: select all and selection count on the left, with Add to download list fixed as the primary action on the right.
- **Cart**: switch between multiple LCSC carts and filter items by group, with both selectors on one compact line. Inspect photos, centered part number, product summaries, unit prices, read-only stock and status; there is no quantity input, subtotal or increment column. Remove items or add parts to the download list, and open the official cart in your browser to check out. Cart and group management actions are not provided. Click rows directly or use Ctrl / Shift multi-selection, hover a thumbnail to preview the product image, and hover or click the part-number column to copy the part number. The bottom action bar matches Favorites.
- **Orders**: search orders by keyword and status; view parts and other items with photos, quantities, prices and amounts in the table area. Order-list columns for order number, order time, amount, order status and payment status, plus order-detail columns for part number, quantity, unit price, amount and category, are centered. Order details support image hover preview, the product summary card and click-to-copy on part numbers, with the return-to-orders button aligned to the right of the header. Add checked parts to the download list with Ctrl / Shift multi-selection and return with filters, page and position preserved.
- Chinese mode uses the mainland LCSC storefront and CNY data; English mode uses LCSC International search with English descriptions and USD prices. International accounts are managed on LCSC.com.

### Messages and window controls

- **Messages**: review notifications shown by the app in one place, filter by type, search titles or message text, copy a message or clear the history; a message list on the left and full details on the right keep the latest 500 entries. Pop-up notices show the remaining time as a gradient border ribbon that shortens as it counts down; regular notices close after about 4 seconds, warnings after about 5 seconds and notices with actions after about 6 seconds.
- **Account and exit**: the account button opens a compact account card with account details, session status and actions, and the popup closes when clicking outside it or switching windows; sign-in credentials are stored encrypted under `%LOCALAPPDATA%\LCSC3D\`, never passwords or verification codes. Closing the main window offers Cancel, Minimize to tray and Exit; task details and a destructive Stop tasks and exit warning appear only when downloads, previews or storefront background tasks are active, and no empty task state is shown otherwise. Check Remember my choice and do not ask again to remember minimizing to tray or exiting; change it back to asking every time in Settings. Active tasks still show the confirmation. After hiding to the tray, a single click does not restore the window; double-click the icon or choose Show main window from the compact context menu instead. The right-click menu offers Show main window, Open settings and Exit.

### Preview and datasheets

- **Five previews**: switch between 3D model, symbol, footprint, product photos and datasheet in the right panel without downloading first; the preview canvas keeps the same size and position across modes without visible jumps.
- **3D models**: locally rendered official OBJ models with WebGL; drag to rotate, scroll to zoom and right-drag to pan.
- **Symbols and footprints**: official SVG artwork with zoom, pan and fit. AD mode offers JLC / AD symbol styles; multi-unit symbols provide a unit selector; KiCad mode uses KiCad style.
- **Product photos**: switch between original images, zoom and pan; double-click a thumbnail to open the gallery.
- **Datasheets**: in-app QtPdf preview with paging, zoom, fit-to-width, external open and saving to the export folder. Ctrl+wheel and zoom buttons anchor zoom at the cursor or view center.

### Export and 3D models

| Target | Formats | Model storage |
| --- | --- | --- |
| Altium Designer | Native `.SchLib` / `.PcbLib` | STEP embedded in `.PcbLib` by default |
| KiCad 9 / 10 | `.kicad_sym` / `.kicad_mod` in `.pretty` | STEP embedded in footprints by default |
| KiCad 8 | `.kicad_sym` / `.kicad_mod` in `.pretty` | External models in `.pretty/LCSC3D.3dshapes/` |

- Export symbols and footprints independently or merge them; supports multi-unit symbols, string pin numbers, common SMD / through-hole footprints, pads, drills, slots, copper regions and vias.
- Merge and append modes can replace or preserve same-name libraries and optionally keep per-part copies. Append to existing libraries, configure project folders and names, and import specified libraries into `.PrjPcb` / `.kicad_pro` project library tables.
- A missing 3D model still produces a usable 2D footprint. Conversion approximations and failures appear in results and logs. AD IntLib generation is not supported.

### Settings, diagnostics and updates

- **Settings** opens as a standalone window with **Appearance & network, Logs & diagnostics, Help, About & support** pages. Every setting applies and is saved immediately when selected or changed; closing Settings keeps the changes, and the first launch opens About & support automatically.
- **Appearance & network**: Simplified Chinese / English, system / light / dark theme, preset or custom accent, button text color, system or installed font, 10–24px text size (default 12px) and close-window behavior; the storefront and update checks independently use the system proxy or connect directly, taking effect for subsequent requests.
- **Logs & diagnostics**: choose the log level, open the log folder, package diagnostics or clear logs; diagnostic packages contain only explicit log and diagnostic fields, exclude credentials, and logging plus crash capture continue after clearing.
- **Help and support**: Settings includes a condensed Help page (Quick start, LCSC Store & account, Export & 3D preview, Updates & diagnostics, Sources & license); About & support shows the version, update check, repository, issue feedback and a **Buy the author some Tokens~** button whose hover or click shows the Alipay and WeChat Pay QR card.
- **Updates and data locations**: startup checks for updates in the background and About & support checks manually; downloads verify SHA-256 and restart to update. Settings, sessions, logs, caches, automatically retained backup files and updates live under `%LOCALAPPDATA%\LCSC3D\`; user-selected export folders are separate.

## Requirements and limitations

- Windows 10 / 11 x64. Downloads, storefront and online previews require internet access; 3D preview requires a WebGL-capable graphics driver.
- Preview and export assist part selection and design. Verify pins, electrical types, dimensions and footprints against datasheets before production use.

## Run from source and build

Development environment: Windows x64 and Python 3.12+.

```powershell
git clone https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu.git
cd LCSC3D-NaT-Yu
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r app/requirements-test.txt
.\.venv\Scripts\python.exe app/main.py
```

During development, run `app/build.ps1` to run targeted regression tests for the changed scope and build the portable application; before a release, run `app/build-release.ps1` to run the full regression suite and build. See the [contribution guide (Chinese)](CONTRIBUTING.md) for development and release procedures.

## License, data sources and feedback

Project code uses [AGPL-3.0-or-later](LICENSE). Copyright in the upstream project belongs to [@Travelerrrrrr](https://github.com/Travelerrrrrr) and upstream contributors; modifications in this fork are provided under the same license. Dependency attribution is in the [third-party notices](app/licenses/THIRD-PARTY.md). Symbols, footprints and models come from the [JLCEDA Official Library](https://lceda.cn/) and the [EasyEDA Official Library](https://easyeda.com/). The software license does not replace the component data's copyright or usage terms.

Report issues through [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues) with the C-number, LCSC3D version, AD / KiCad version, selected formats, error messages and screenshots. For logs, package diagnostics from **Settings → Logs & diagnostics**.

## Acknowledgments

First, thanks to the original author [@Travelerrrrrr](https://github.com/Travelerrrrrr) for creating and open-sourcing [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D), and to all upstream contributors. Thanks also to [uPesy/easyeda2kicad.py](https://github.com/uPesy/easyeda2kicad.py) for ideas and reference material on converting EasyEDA / LCSC components to KiCad.