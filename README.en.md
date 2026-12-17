<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/assets/branding/lc-lib-logo-dark.svg">
    <img src="app/assets/branding/lc-lib-logo.svg" width="360" alt="LC-Lib Conversion Tools">
  </picture>
</p>

[简体中文](README.md) | **English**

# LC-Lib Conversion Tools

**Design By Insight, Not Hindsight**

[![Release](docs/images/release-badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![Windows build](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml)
[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

**A portable Windows part-library tool for hardware and PCB design.** Find parts through the LCSC storefront or by C-number, preview 3D models, symbols, footprints, product photos and PDF datasheets directly, and batch-export Altium Designer / KiCad libraries with 3D models plus STEP / OBJ / PDF files. Built-in footprint geometry checks, IPC-7351 nominal comparison for passive chips, 3D model size/placement consistency checks based on LCSC EDA library models, and footprint/3D dimension checks against a manually confirmed datasheet baseline; the AI service page in Settings is a reserved placeholder marked as not developed.

Run the single-file `LC-Lib.Conversion.Tools.exe` directly, or extract `LC-Lib.Conversion.Tools-directory.zip` once and run the extraction-free directory edition; no Python installation or target EDA installation is required. STEP models are attached to footprints by default (embedded in AD PcbLib and KiCad 9/10, external models for KiCad 8).

**[Download for Windows](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools.exe)** · [Directory edition](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools-directory.zip) · [Full source package](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools.zip) · [User guide (Chinese)](app/README.md) · [Report an issue](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)

> This project is maintained from [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) by [@Travelerrrrrr](https://github.com/Travelerrrrrr) and is an unofficial fork, not an official release by the original author. Upstream copyright remains with the original author and contributors; this fork follows [AGPL-3.0-or-later](LICENSE), retains upstream notices and [third-party notices](app/licenses/THIRD-PARTY.md), and provides modifications under the same license.

## Brand mark

The software is named **LC-Lib Conversion Tools** and uses the "chip cube" mark.

- **Purpose**: distinguish this independently maintained fork from the original author's [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) releases, so users do not mistake it for an official build published or endorsed by the original author.
- **Visual features**: a white isometric cube sits on a rounded blue tile with three leads on each side; the cube represents 3D models and the leads represent electronic components. Vector paths and facet shading keep the mark clear in light and dark themes and from 16 to 256 px.
- **Scope**: used across the app and Windows EXE icon, title bar, sign-in page, Settings → About & Support, and both READMEs.

## Interface preview

> Account and local path details in the screenshots are masked.

<table>
  <tr>
    <td width="50%"><img src="docs/images/readme/workspace-3d.png" alt="3D model preview and download list"><br><b>Workspace and 3D preview</b>: load parts in batches, manage the download list on the left and inspect official 3D models on the right.</td>
    <td width="50%"><img src="docs/images/readme/datasheet-pdf.png" alt="In-app PDF datasheet preview"><br><b>In-app PDF datasheet preview</b>: page, zoom and fit to width without leaving the app.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/readme/store-favorites.png" alt="Favorites with product description preview"><br><b>Refined storefront UI</b>: favorites, cart and search share clear tables with hover product summaries.</td>
    <td width="50%"><img src="docs/images/readme/store-cart.png" alt="Cart with hover product summary"><br><b>Cart and image previews</b>: browse photos, part numbers, summaries, reference prices, stock and status on one screen and import checked parts.</td>
  </tr>
</table>

## Key features

- **Interface and interaction**: a redesigned light/dark card UI; Settings is organized into Appearance & network, AI service, Logs & diagnostics, Help and About & support, with changes applied immediately and About & support opened on first launch; draggable download/preview divider; tray restore by double-click or context menu; centered order columns and a responsive detail preview image.
- **Download list**: enter C-numbers or import parts from the storefront, with automatic titles, brands, stock and reference prices; deduplicated appending, check/invert selection, cancellation and batch downloads; headers and cell contents are centered.
- **LCSC storefront**: **product search, category filters, favorites, cart, orders** and **import to download list**; paging, cross-page selection, click-to-copy part numbers and image/description previews; mainland storefront in Chinese and LCSC International in English.
- **Five previews**: 3D models (WebGL), symbols, footprints, product photos and **in-app PDF datasheet preview**; 3D and symbol/footprint views render through the system Microsoft Edge WebView2 runtime while PDFs use bundled QtPdf, with paging, zoom, fit-to-width and save; product photos support previous / next, wheel zoom and Ctrl+wheel switching; aligned two-column parameter tables; datasheets resolve the official item page through the EDA part id first, unaffected by storefront search re-authentication.
- **Export and 3D**: Altium Designer `.SchLib` / `.PcbLib` and KiCad 8 / 9 / 10 symbol and footprint libraries with merge, append and project-library import; usable 2D footprints remain available when a 3D model is missing.
- **Footprint and 3D model checks, manual datasheet verification**: automatic deterministic checks in the footprint preview and during export for symbol pin vs. pad numbers, pad overlap, drills and annular rings, slots, multi-layer pads, abnormal extents and silkscreen presence, with a canvas scan HUD showing real stages and results; two-terminal SMD resistors, capacitors and inductors are compared with IPC-7351 nominal density (B) reference pads for pitch, length and width with graded warnings (manufacturer datasheet land patterns take precedence over IPC references). The 3D model preview uses the same canvas scan HUD and result card: it transforms the OBJ model envelope linked by the LCSC EDA library by placement parameters and compares it with the footprint pad extent and L/W/H annotations in package/model names, showing a top-view alignment diagram and numbered markers for offset, scale errors, ~90° orientation mismatches and dimension deviations; passing automatic checks close automatically, while warnings/errors or manual checks keep the process and result on canvas until Hide check is clicked. The preview header uses one unified row of status chips for Footprint check, 3D check and Datasheet check (Unchecked / Checking / Passed / Confirmed / Review / Error); clicking the footprint or 3D chip re-runs the check, and clicking the Datasheet check chip opens an in-app PDF review dialog: the left side embeds the datasheet PDF with paging and zoom, and the right side lists candidate dimensions extracted from PDF text by local rules with page numbers and source snippets (no AI); clicking a candidate jumps to that PDF page, and values take effect only after manual confirmation against the original text. Confirmed values compare footprint pad count, pitch, pad width/length and outer span, plus 3D body L/W/H (90° L/W swap allowed) and model center offset; values beyond tolerance warn and beyond twice tolerance error. Datasheets containing multiple package variants are not auto-filled and require manual entry for the current package. **Data scope**: without a manual datasheet check, checks only compare the LCSC EDA library OBJ against footprint and name annotations; even after manual confirmation, Pin 1 polarity/pin semantics and manufacturer CAD/STEP model comparison are not included, and a match with datasheets or the physical part is not guaranteed. Every result banner shows the disclaimer "Calibration cannot guarantee accuracy; verify again before production use". The **Settings → AI service** page is currently a reserved placeholder marked as not developed; footprint checks, IPC comparison, manual datasheet checks and 3D model verification do not rely on AI.
- **Slim distribution and native core**: 3D and symbol/footprint previews use the system WebView2 runtime instead of bundling Chromium, keeping the single-file EXE around 36 MB; an extraction-free directory edition is also available (extract once and run directly, with no per-launch extraction); footprint geometry and IPC checks, IR structure validation and EasyEDA custom pad outline recognition run in the bundled native CLI core over a JSON protocol with an automatic fallback to the built-in implementation, leaving the Python UI as interaction and glue layer.
- **Reliability and diagnostics**: network retries, task cancellation and stale-response filtering; log levels, diagnostic packaging and continued logging after clearing; settings, logs and caches live under `%LOCALAPPDATA%\LCSC3D\`.

## Quick start

Download and run `LC-Lib.Conversion.Tools.exe`, or extract `LC-Lib.Conversion.Tools-directory.zip` and run the executable inside (Windows 10 / 11 x64). The single-file EXE updates by downloading and replacing itself; the directory edition directs users to download and extract the new directory package from the releases page. Downloads, the storefront and online previews require internet access; 3D and symbol/footprint previews require the system Microsoft Edge WebView2 runtime (included with Windows 11 and normally installed with Edge on Windows 10), and 3D preview requires a WebGL-capable graphics driver. See the [user guide (Chinese)](app/README.md) for usage and the [contribution guide](CONTRIBUTING.md) for source builds and release procedures.

## Sponsor and support

<p align="center">
  <img src="app/assets/branding/sponsor-qr.png" width="360" alt="Alipay and WeChat Pay QR codes">
  <br>
  <a href="app/assets/branding/sponsor-qr.png"><img src="docs/images/readme/button-sponsor-en.svg" height="32" alt="Buy the author some Tokens~"></a>
  <br>
  <sub>Thank you for supporting LC-Lib Conversion Tools! · Alipay / WeChat Pay<br>You may also sponsor and support the original author directly. Many thanks to the original author for their work: <a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## License and credits

Project code uses [AGPL-3.0-or-later](LICENSE). Upstream copyright belongs to [@Travelerrrrrr](https://github.com/Travelerrrrrr) and contributors. Symbols, footprints and models come from the [JLCEDA Official Library](https://lceda.cn/) and [EasyEDA Official Library](https://easyeda.com/); the software license does not replace the component data's own copyright or usage terms. Report issues through [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues).
