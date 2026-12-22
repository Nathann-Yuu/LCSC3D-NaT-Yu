<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/assets/branding/lc-lib-logo-dark.svg">
    <img src="app/assets/branding/lc-lib-logo.svg" width="360" alt="LC-Lib Conversion Tools">
  </picture>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · <b>English</b>
</p>

<h1 align="center">LC-Lib Conversion Tools</h1>

<p align="center"><i>Design By Insight, Not Hindsight</i></p>

<p align="center">
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest"><img src="https://img.shields.io/github/v/release/Nathann-Yuu/LCSC3D-NaT-Yu?label=release&amp;color=007ec6" alt="Release"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml"><img src="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg" alt="Windows build"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest"><img src="https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6" alt="Windows 10 / 11 x64"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue.svg" alt="License: AGPL-3.0"></a>
</p>

---

**A portable Windows part-library tool for hardware and PCB design.** Find parts through the LCSC storefront or by C-number, preview symbols, footprints, 3D models, product photos and PDF datasheets in that order, and batch-export Altium Designer / KiCad / Cadence libraries with 3D models plus STEP / OBJ / PDF files, optionally with an Excel BOM list.

Built-in footprint geometry checks, IPC-7351 nominal comparison for passive chips, 3D model size/placement consistency checks based on LCSC EDA library models, and footprint/3D dimension checks against a manually confirmed datasheet baseline in an embedded PDF review dialog. The AI service page in Settings is a reserved placeholder marked as not developed.

Run the single-file `LC-Lib.Conversion.Tools.exe` directly, or extract `LC-Lib.Conversion.Tools-directory.zip` once and run the extraction-free directory edition; no Python installation or target EDA installation is required. STEP models are attached to footprints by default (embedded in AD PcbLib and KiCad 9/10, external models for KiCad 8).

<p align="center">
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools.exe"><b>Download for Windows</b></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools-directory.zip">Directory edition</a>
  &nbsp;·&nbsp;
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools.zip">Full source package</a>
  &nbsp;·&nbsp;
  <a href="app/README.md">User guide (Chinese)</a>
  &nbsp;·&nbsp;
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues">Report an issue</a>
</p>

> This project is maintained from [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) by [@Travelerrrrrr](https://github.com/Travelerrrrrr) and is an unofficial fork, not an official release by the original author. Upstream copyright remains with the original author and contributors; this fork follows [AGPL-3.0-or-later](LICENSE), retains upstream notices and [third-party notices](app/licenses/THIRD-PARTY.md), and provides modifications under the same license. See [Trademarks, non-affiliation and third-party data](TRADEMARKS.md).

## Interface preview

> Account and local path details in the screenshots are masked.

### 3D check · Scan in progress

<p align="center">
  <img src="docs/images/readme/check-3d-scan.png" alt="3D model check scan in progress" width="100%">
</p>

<p align="center"><sub>Shows the real check stages — read part data → fetch LCSC model → apply placement alignment → compare dimensions and nominal values — and finishes with a result card.</sub></p>

### 3D check · Result and dismiss

<p align="center">
  <img src="docs/images/readme/check-3d-result.png" alt="3D model check result card and dismiss button" width="100%">
</p>

<p align="center"><sub>Suspicious items are numbered on the top-view alignment diagram and matched to the list. Dismiss check sits just above the result card edge so it never covers the text.</sub></p>

### Footprint check · Canvas scan HUD

<p align="center">
  <img src="docs/images/readme/check-footprint.png" alt="Footprint check scan HUD" width="100%">
</p>

<p align="center"><sub>The footprint canvas shows pad targeting, check stages and pass / review / error results, while the header mirrors them in a unified status chip.</sub></p>

### Datasheet check · Embedded PDF dialog

<p align="center">
  <img src="docs/images/readme/datasheet-review.png" alt="Datasheet check dialog with parameter diagram and field table" width="100%">
</p>

<p align="center"><sub>The datasheet PDF is embedded on the left, while the right side provides a parameter diagram, candidate values, page numbers and source snippets. The dialog resizes freely, the diagram adapts to the detected package type, and ICs, passives, diodes and transistors share the same set of fields.</sub></p>

### Symbol preview and merged-view entry

<p align="center">
  <img src="docs/images/readme/symbol-preview.png" alt="Symbol preview, five preview tabs and merged-view entry" width="100%">
</p>

<p align="center"><sub>The symbol preview renders the official SVG directly; the header orders Symbol / Footprint / 3D model / Product photos / Datasheet alongside the Merged view entry, with a compact symbol style selector for AD targets.</sub></p>

### Symbol split and complete symbol unit

<p align="center">
  <img src="docs/images/readme/symbol-split.png" width="49%" alt="Symbol split dialog with All IO, unit filtering and pin aliases">
  <img src="docs/images/readme/complete-symbol-unit.png" width="49%" alt="Complete symbol unit dialog when Symbol split is unchecked">
</p>

<p align="center"><sub>All IO shows every pin while selecting a unit filters to its pins; double-click a unit to rename it or a pin name to append aliases while keeping the original. With Symbol split unchecked, edit the same pins as one Complete symbol unit.</sub></p>

### Dark theme and Cadence export

<p align="center">
  <img src="docs/images/readme/dark-workspace.png" width="49%" alt="Dark theme workspace with white AD-style symbol preview">
  <img src="docs/images/readme/cadence-export.png" width="49%" alt="Cadence export options and no-installation message">
</p>

<p align="center"><sub>The dark theme affects the interface only while the symbol preview keeps its white canvas and original software style colors; without a local Cadence installation the version selector shows “No Cadence installation detected” and OrCAD / Allegro options remain available.</sub></p>

### Startup support popup

<p align="center">
  <img src="docs/images/readme/support-popup.png" alt="Sponsor QR popup shown at startup" width="70%">
</p>

<p align="center"><sub>The sponsor QR popup opens automatically on the first 7 launches and no longer opens on its own after that; it remains available from About &amp; support. Clicking outside only hides the QR card, sidebar sections switch normally, and the top-right close button or Esc exits settings.</sub></p>

### Merged view · Pin / pad tracking

<p align="center">
  <img src="docs/images/readme/merged-view-tracking.png" alt="Merged view pin highlight and tracking" width="100%">
</p>

<p align="center"><sub>Clicking a symbol pin or footprint pad highlights the actual artwork on both sides in emerald green; the other pane centers and tracks it with a brief locating glow, while the footprint shows white pad numbers and the footer lists pin and pad dimensions.</sub></p>

### Workspace and 3D model preview

<p align="center">
  <img src="docs/images/readme/workspace-3d.png" alt="3D model preview and download list" width="100%">
</p>

<p align="center"><sub>Load parts in batches, manage the download list on the left and inspect the 3D model linked by the LCSC EDA library on the right.</sub></p>

### In-app PDF datasheet preview

<p align="center">
  <img src="docs/images/readme/datasheet-pdf.png" alt="In-app PDF datasheet preview" width="100%">
</p>

<p align="center"><sub>Page, zoom and fit to width without leaving the app; after zooming in, hold Space for hand-drag panning.</sub></p>

### LCSC storefront · Favorites and cart

<p align="center">
  <img src="docs/images/readme/store-favorites.png" alt="LCSC storefront favorites with product description preview" width="100%">
</p>

<p align="center"><sub>Favorites, cart, search and orders share clear tables with paging, cross-page selection, click-to-copy part numbers and hover product summaries.</sub></p>

<p align="center">
  <img src="docs/images/readme/store-cart.png" alt="LCSC storefront cart with product description preview" width="100%">
</p>

<p align="center"><sub>Browse photos, part numbers, summaries, reference prices, stock and status on one screen, then import selected parts into the download list.</sub></p>

## Key features

### Interface and interaction

- **Unified card UI**: light and dark themes; the symbol preview keeps a white canvas so each software symbol style has accurate colors; the preview header uses one consistent row of status chips for Footprint check, 3D check and Datasheet check — click a chip to re-run a check or open the datasheet review dialog.
- **Settings hub**: organized into Appearance & network, AI service, Logs & diagnostics, Help and About & support, with changes applied immediately; About & support and the sponsor QR popup open automatically on the first 7 launches and no longer open on their own after that, while remaining available from settings — clicking outside hides the QR card, sidebar sections switch normally, and the close button or Esc exits settings; Appearance & network fits without a right-hand scrollbar, and the sidebar version label displays completely on two lines.
- **Window and layout**: the download/preview divider is draggable and restores its default proportion on double-click; preview content keeps a stable canvas size when switching views; tray restore by double-click or context menu; key order columns and download-list headers/cells are centered, and the detail preview scales with the window.

### Parts and download list

- Enter C-numbers or import parts from the storefront, with automatic titles, brands, stock and reference prices; the Chinese UI prefers mainland CNY prices (`¥`, using the remembered sign-in session first and then mainland CNY reference prices from LCSC EDA component data) while English uses LCSC International USD prices (`US$`); newline, space and comma separators are accepted, and repeated loads append without duplicates.
- Check/invert selection, delete checked parts, preview, cancel and batch-download; first-column checkboxes toggle independently with a single click; clicking other cells follows the store table rule of selecting and checking only that row, with Ctrl / Shift multi-selection; deleting a list entry does not remove downloaded files.
- The default export folder is the `LCSC3D\downloads` folder next to the portable EXE, and can be changed in the UI.

### LCSC storefront

- Covers **product search, category filters, favorites, cart, orders** and **import to download list**.
- **Product search**: search by C-number, part number or keyword and filter the current page locally by category, brand and package; supports paging, cross-page selection, read-only price / stock / status and product image/text previews, plus click-to-copy part numbers.
- **Favorites**: sign in with WeChat QR, account/password or SMS code entirely in native in-app UI; then search favorites, add or remove favorites and import to the download list or cart. Login is remembered by default and the session is stored with system encryption.
- **Cart**: switch between multiple carts and filter by group; the selector always shows an accurate item count (including `(0)` after clearing) and refreshes on reload/removal. Review product photos, part numbers, summaries, reference prices, stock and status, remove items, import to the download list or open the storefront cart in the system browser to check out. Order filter and other dropdowns share the themed rounded panel style, show at most six rows, and center the selected item.
- **Orders**: review order lists and order details with key columns centered.
- **Import to download list**: search, favorites and cart all support selecting multiple parts and importing them in one step; first-column checkboxes toggle individually with a single click, while Ctrl / Shift multi-selection remains available on other cells; the mainland storefront is used in Chinese and LCSC International in English.

### Five previews and merged view

- **Symbol / footprint**: official SVG previews with zoom, pan and fit to window; symbol or footprint data not yet drawn officially shows a neutral “Not drawn yet…” placeholder; Altium Designer targets can switch between JLCEDA / AD symbol styles and multi-unit symbols; with Symbol split enabled, the symbol preview shows each split unit in order using real pin artwork and pin aliases; official multi-unit symbols disable a second split; the symbol preview keeps a white canvas in dark theme so JLCEDA / AD / KiCad style colors are not rewritten.
- **3D model / product photos / PDF datasheet**: 3D models support rotation, zoom and pan, resolving the model link from the official footprint record when the legacy component API is absent; product photos support switching, zoom and drag-panning and fall back to official product pages when storefront search is restricted; PDF datasheets use the embedded QtPdf viewer with paging, zoom, fit-to-width and save, falling back to the LCSC International datasheet link when the official product page is gated.
- **Merged view**: shows symbol, footprint and 3D model side by side. Clicking a pin or pad highlights the actual artwork in both panes, shows white pad numbers, and makes the other pane zoom and center on the match while playing a brief lock-on corner-bracket and diffusing crosshair highlight; pin hotspots are anchored to the drawn pin line rather than the name text; the footer shows pin number, name and pad dimensions.
- Preview tabs are ordered Symbol / Footprint / 3D model / Product photos / Datasheet. 3D and symbol/footprint previews use the system WebView2 runtime, and storefront tables show hover summaries.

### Checks and datasheet review

- **Unified status chips**: Footprint check, 3D check and Datasheet check share one status set (Unchecked / Checking / Passed / Confirmed / Review / Error) with details on hover.
- **Footprint check**: checks symbol pin vs. pad numbers, pad overlap, drills and annular rings, slots, multi-layer pads, abnormal extents and silkscreen; two-terminal SMD passives are compared with IPC-7351 nominal density (B) references with graded warnings, and manufacturer land patterns take precedence. A canvas scan HUD shows stages and results, and the scan starts only after the footprint SVG has loaded; missing footprints show a friendly inline message.
- **3D check**: transforms the LCSC EDA library OBJ envelope with placement parameters and compares it with pad extents and L/W/H annotations in package/model names; numbered markers on a top-view diagram flag offset, scale, 90° orientation and dimension deviations, with results shown after the model loads and missing models reported inside the UI without native error dialogs.
- **Datasheet review**: an embedded PDF dialog shows the datasheet on the left and, on the right, a package-specific parameter diagram plus local-rule candidate values, pages and snippets; no AI is used and unlabelled dimensions are not guessed. Candidates apply only after manual confirmation and Save and re-check.
- **Comparison and scope**: confirmed values compare pad count, pitch, width/length, outer span, through-hole drill and 3D body dimensions / center offset; deviations beyond tolerance warn and beyond twice tolerance error. Pin 1 semantics and manufacturer CAD/STEP comparison are not included; verification cannot guarantee accuracy, so verify again before production use.
- **AI service**: the Settings AI service page is a reserved placeholder and is not developed; all checks are independent of AI.

### Export and 3D

- Batch download and export Altium Designer `.SchLib` / `.PcbLib`, KiCad 8 / 9 / 10 and Cadence OrCAD `.olb` / Allegro footprint libraries, with merge, append and project-library import; append settings open in a standalone settings popup.
- **Cadence compatibility**: automatically detects local SPB / OrCAD 16.6 (32-bit) and 17.2–24.x (64-bit) toolchains; the version selector shows “Auto (latest: version)” when installed and “No Cadence installation detected” otherwise, with compatibility details moved to a hover tooltip. OrCAD symbols are exported as native `.olb` files and fall back to EDIF (`.edf` + `EDI2CAP.CFG`) when OrCAD is not installed; Allegro footprints produce `.dra` / `.psm` / `.pad` / `.ssm` files and require a local Allegro installation with an available license, with optional STEP binding.
- STEP models are attached to footprints by default (embedded in AD PcbLib and KiCad 9/10, external models for KiCad 8, optional binding for Allegro footprints); an option strips thin logo geometry from official STEP files (available only when STEP is selected, or when the matching footprint library and footprint 3D binding are selected), and usable 2D footprints remain available when a 3D model is missing.
- **Symbol split**: enable “Symbol split” to group pins automatically by prefix / function; the “Edit groups…” popup lists All IO plus each unit on the left and shows only the selected unit's pins on the right, with centered headers and centered pin-number / unit columns; double-click a unit to rename it and double-click a pin name to append aliases (for example `PD6/SCL/USB_DP/TIM3_CH1`) while the original name must remain and cannot be deleted; move units up / down, merge or delete them, move selected pins into the current unit, split them into a standalone unit or restore automatic grouping. With Symbol split unchecked, the popup title shows Complete symbol unit and the left list shows a single All IO group that can still be renamed and edited; saved grouping and pin aliases are stored per part number and applied to previews and exports, while official multi-unit symbols disable a second split and remain unchanged.
- Optional Excel BOM export (`.xlsx`) records part number, model, brand, package, stock, unit price, description, status and notes; it can be generated alone or alongside models and libraries in a batch.
- Existing libraries and projects are backed up before modification, with merged multi-part export and per-part standalone export.

### Slim distribution, native core and diagnostics

- 3D and symbol/footprint previews use the system WebView2 runtime instead of bundling Chromium, keeping the single-file EXE around 36 MB; an extraction-free directory edition is also available (extract once and run directly, with no per-launch extraction).
- Footprint geometry and IPC checks, IR structure validation and EasyEDA custom pad outline recognition run in the bundled native CLI core over a JSON protocol with an automatic fallback to the built-in implementation.
- Network retries, task cancellation and stale-response filtering; log levels, diagnostic packaging and continued logging after clearing; settings, logs and caches live under `%LOCALAPPDATA%\LCSC3D\`.

## Quick start

Download and run `LC-Lib.Conversion.Tools.exe`, or extract `LC-Lib.Conversion.Tools-directory.zip` and run the executable inside (Windows 10 / 11 x64).

The single-file EXE updates by downloading and replacing itself; the directory edition directs users to download and extract the new directory package from the releases page. Downloads, the storefront and online previews require internet access; 3D and symbol/footprint previews require the system Microsoft Edge WebView2 runtime (included with Windows 11 and normally installed with Edge on Windows 10), and 3D preview requires a WebGL-capable graphics driver.

See the [user guide (Chinese)](app/README.md) for usage and the [contribution guide](CONTRIBUTING.md) for source builds and release procedures.

## Sponsor and support

<p align="center">
  <img src="app/assets/branding/sponsor-qr.png" width="360" alt="Alipay and WeChat Pay QR codes">
  <br><br>
  <a href="app/assets/branding/sponsor-qr.png"><img src="docs/images/readme/button-sponsor-en.svg" height="32" alt="Buy the author some Tokens~"></a>
  <br><br>
  <sub>Thank you for supporting LC-Lib Conversion Tools! · Alipay / WeChat Pay<br>The support page opens automatically on the first 7 launches and no longer opens on its own after that; it remains available from About &amp; support. Clicking outside hides the QR card, while closing or pressing Esc exits settings.<br>You may also sponsor and support the original author directly. Many thanks to the original author for their work: <a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## License and credits

Project code uses [AGPL-3.0-or-later](LICENSE). Upstream copyright belongs to [@Travelerrrrrr](https://github.com/Travelerrrrrr) and contributors. Symbols, footprints, models and storefront data come from the [JLCEDA Official Library](https://lceda.cn/), [EasyEDA Official Library](https://easyeda.com/) and LCSC / LCSC International; the software license does not replace the component data's own copyright or usage terms. This project is not affiliated with those platforms or EDA vendors; see [Trademarks, non-affiliation and third-party data](TRADEMARKS.md) and [third-party notices](app/licenses/THIRD-PARTY.md). Report issues through [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues).