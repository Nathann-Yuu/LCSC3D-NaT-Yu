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
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest"><img src="docs/images/release-badge.svg" alt="Release"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml"><img src="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg" alt="Windows build"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest"><img src="https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6" alt="Windows 10 / 11 x64"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue.svg" alt="License: AGPL-3.0"></a>
</p>

---

**A portable Windows part-library tool for hardware and PCB design.** Find parts through the LCSC storefront or by C-number, preview symbols, footprints, 3D models, product photos and PDF datasheets in that order, and batch-export Altium Designer / KiCad libraries with 3D models plus STEP / OBJ / PDF files.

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

> This project is maintained from [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) by [@Travelerrrrrr](https://github.com/Travelerrrrrr) and is an unofficial fork, not an official release by the original author. Upstream copyright remains with the original author and contributors; this fork follows [AGPL-3.0-or-later](LICENSE), retains upstream notices and [third-party notices](app/licenses/THIRD-PARTY.md), and provides modifications under the same license.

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

- **Unified card UI**: light and dark themes; the preview header uses one consistent row of status chips for Footprint check, 3D check and Datasheet check — click a chip to re-run a check or open the datasheet review dialog.
- **Settings hub**: organized into Appearance & network, AI service, Logs & diagnostics, Help and About & support, with changes applied immediately and About & support opened on first launch; Appearance & network fits without a right-hand scrollbar, and the sidebar version label displays completely on two lines.
- **Window and layout**: the download/preview divider is draggable and restores its default proportion on double-click; preview content keeps a stable canvas size when switching views; tray restore by double-click or context menu; key order columns and download-list headers/cells are centered, and the detail preview scales with the window.

### Parts and download list

- Enter C-numbers or import parts from the storefront, with automatic titles, brands, stock and reference prices; the Chinese UI prefers mainland CNY prices (`¥`, using the remembered sign-in session first and then mainland CNY reference prices from LCSC EDA component data) while English uses LCSC International USD prices (`US$`); newline, space and comma separators are accepted, and repeated loads append without duplicates.
- Check/invert selection, delete checked parts, preview, cancel and batch-download; deleting a list entry does not remove downloaded files.
- The default export folder is the `LCSC3D\downloads` folder next to the portable EXE, and can be changed in the UI.

### LCSC storefront

- Covers **product search, category filters, favorites, cart, orders** and **import to download list**.
- **Product search**: search by C-number, part number or keyword and filter the current page locally by category, brand and package; supports paging, cross-page selection, read-only price / stock / status and product image/text previews, plus click-to-copy part numbers.
- **Favorites**: sign in with WeChat QR, account/password or SMS code entirely in native in-app UI; then search favorites, add or remove favorites and import to the download list or cart. Login is remembered by default and the session is stored with system encryption.
- **Cart**: switch between multiple carts and filter by group; the selector always shows an accurate item count (including `(0)` after clearing) and refreshes on reload/removal. Review product photos, part numbers, summaries, reference prices, stock and status, remove items, import to the download list or open the storefront cart in the system browser to check out. Order filter and other dropdowns share the themed rounded panel style, show at most six rows, and center the selected item.
- **Orders**: review order lists and order details with key columns centered.
- **Import to download list**: search, favorites and cart all support selecting multiple parts and importing them in one step; the mainland storefront is used in Chinese and LCSC International in English.

### Five previews and merged view

- **Symbol / footprint**: official SVG previews with zoom, pan and fit to window; for Altium Designer targets you can switch between JLCEDA / AD symbol styles and multi-unit symbols; the symbol style selector uses a compact fixed width instead of stretching across the preview header. Preview mode buttons are ordered Symbol / Footprint / 3D model / Product photos / Datasheet.
- **3D model**: WebGL rendering of LCSC EDA library models with drag-to-rotate, wheel zoom, right-drag pan and fit to window.
- **Product photos**: official storefront original images with smooth scaling; previous / next, wheel zoom, Ctrl+wheel switching and drag-to-pan; the current frame stays visible until the next image loads.
- **PDF datasheet**: in-app QtPdf preview with paging, zoom, fit-to-width and save; after zooming beyond the viewport, hold Space for hand-drag panning; datasheets resolve the official item page through the EDA part id first, falling back to the official LCSC International product page's datasheet link when the domestic page is gated.
- **Merged view**: click Merged view in the preview header to open an independent popup showing symbol, footprint and 3D model side by side; clicking a symbol pin or footprint pad highlights the actual pin/pad artwork in both the symbol and footprint with a dedicated high-contrast emerald-green color (without overlay boxes or number badges) and overlays white pad numbers from the official pad attributes; the footer shows the pin number, name, pad outer size and inner hole diameter. Clicking a pin or pad on one side makes the other view track it automatically, centering the matching element with a modest zoom when needed and playing a brief emerald locating glow before leaving the actual element highlighted; symbols and footprints support cursor-anchored wheel zoom, pan and fit, and the 3D model supports rotate, zoom and pan. The popup stays non-modal and off the topmost layer, allowing work in the main window, and closes from the title bar, the Close button or Esc.
- 3D and symbol/footprint previews render through the system Microsoft Edge WebView2 runtime; product parameters use aligned two-column tables and storefront tables show hover image/text summaries.

### Checks and datasheet review

- **Unified status chips**: Footprint check, 3D check and Datasheet check in the preview header share one status set (Unchecked / Checking / Passed / Confirmed / Review / Error), with details on hover.
- **Footprint check**: automatic deterministic checks in the footprint preview and during export for symbol pin vs. pad numbers, pad overlap, drills and annular rings, slots, multi-layer pads, abnormal extents and silkscreen presence, with a canvas scan HUD showing real stages and results; two-terminal SMD resistors, capacitors and inductors are compared with IPC-7351 nominal density (B) reference pads for pitch, length and width with graded warnings (manufacturer datasheet land patterns take precedence over IPC references). On warnings/errors or manual checks the result stays on canvas until Dismiss check, located just above the result card edge, is clicked.
- **3D check**: transforms the OBJ model envelope linked by the LCSC EDA library by placement parameters and compares it with the footprint pad extent and L/W/H annotations in package/model names, showing offset, scale errors, ~90° orientation mismatches and dimension deviations on a top-view alignment diagram with numbered markers; the result waits until the 3D model finishes loading in the canvas before displaying and finishing the scan. Passing automatic checks close automatically, while warnings/errors or manual checks keep the process and result until Dismiss check above the result card edge is clicked.
- **Datasheet check**: clicking the Datasheet check status chip opens a standalone compact embedded PDF review dialog (no native system dialogs). The left side shows the datasheet PDF with paging and zoom; the right side switches to a package-specific parameter diagram based on the detected package type (BGA / grid array, through-hole, quad-sided IC, dual-sided IC, two-terminal chip, or a generic fallback), marking L / W / H / e / b / l / d / X / Y and pad/pin count, plus candidate values, page numbers and source snippets extracted from PDF text by local rules (no AI), including repeated outline/land-pattern dimensions such as `2X 0.95` pitch and `6X (1.1)` / `6X (0.6)` pads. Unlabelled outline dimensions remain blank instead of being guessed; explicit extraction replaces stale fields and flags differences from a confirmed baseline for review. Clicking a candidate jumps to that page; fields accept direct typing and clearing returns them to unset. The dialog is larger by default, centered and freely resizable by edges or corners; ICs and passives, diodes and transistors share the same field set — fill in dimensions from the datasheet or recommended land pattern and leave inapplicable fields blank.
- **Manual confirmation and comparison**: candidates never apply automatically; confirm against the original text and click Save and re-check. Confirmed values compare footprint pad count, pitch, pad width/length, outer span and through-hole pad inner diameter (pad width/length and drill use medians over numbered pads; irregular polygon/oval pads use their outer extents), with outer spans X/Y automatically matched to the corresponding axis orientation (axis swap is recorded); 3D body L/W/H (90° L/W swap allowed) and model center offset are also compared; values beyond tolerance warn and beyond twice tolerance error. Datasheets containing multiple package variants are not auto-filled and require manual entry for the current package. When a footprint name declares a lead span `LS`, the 3D envelope is checked against the lead-inclusive span instead of body width `W`, and axes covered by the manual baseline do not produce duplicate name-annotation findings. Footprint / 3D chips count native checks while the Datasheet check chip and HUD summary report manual baseline results separately, with errors and warnings counted independently.
- **Data scope**: without a manual datasheet check, checks only compare the LCSC EDA library OBJ against footprint and name annotations; even after manual confirmation, Pin 1 polarity/pin semantics and manufacturer CAD/STEP model comparison are not included, and a match with datasheets or the physical part is not guaranteed. Every result banner shows the disclaimer "Verification cannot guarantee accuracy; verify again before production use".
- **AI service**: the **Settings → AI service** page is currently a reserved placeholder marked as not developed; footprint checks, IPC comparison, datasheet checks and 3D model verification do not rely on AI.

### Export and 3D

- Altium Designer `.SchLib` / `.PcbLib` and KiCad 8 / 9 / 10 symbol and footprint libraries, with merge, append and project-library import.
- STEP models are attached to footprints by default (embedded in AD PcbLib and KiCad 9/10, external models for KiCad 8); usable 2D footprints remain available when a 3D model is missing.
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
  <sub>Thank you for supporting LC-Lib Conversion Tools! · Alipay / WeChat Pay<br>You may also sponsor and support the original author directly. Many thanks to the original author for their work: <a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## License and credits

Project code uses [AGPL-3.0-or-later](LICENSE). Upstream copyright belongs to [@Travelerrrrrr](https://github.com/Travelerrrrrr) and contributors. Symbols, footprints and models come from the [JLCEDA Official Library](https://lceda.cn/) and [EasyEDA Official Library](https://easyeda.com/); the software license does not replace the component data's own copyright or usage terms. Report issues through [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues).