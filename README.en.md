<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/assets/branding/lcsc3d-logo-dark.svg">
    <img src="app/assets/branding/lcsc3d-logo.svg" width="360" alt="LCSC3D">
  </picture>
</p>

[简体中文](README.md) | **English**

# LCSC3D NaT Yu

**Design By Insight, Not Hindsight**

[![Release](docs/images/release-badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![Windows build](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml)
[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

**A portable Windows part-library tool for hardware and PCB design.** Find parts through the LCSC storefront or by C-number, preview 3D models, symbols, footprints, product photos and PDF datasheets directly, and batch-export Altium Designer / KiCad libraries with 3D models plus STEP / OBJ / PDF files.

Run `LCSC3D.exe` directly; no Python installation or target EDA installation is required. STEP models are attached to footprints by default (embedded in AD PcbLib and KiCad 9/10, external models for KiCad 8).

**[Download for Windows](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LCSC3D.exe)** · [Full source package](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LCSC3D.zip) · [User guide (Chinese)](app/README.md) · [Report an issue](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)

> This project is maintained from [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) by [@Travelerrrrrr](https://github.com/Travelerrrrrr) and is an unofficial fork, not an official release by the original author. Upstream copyright remains with the original author and contributors; this fork follows [AGPL-3.0-or-later](LICENSE), retains upstream notices and [third-party notices](app/licenses/THIRD-PARTY.md), and provides modifications under the same license.

## Brand mark update

To communicate the product's positioning more directly on the taskbar, desktop shortcut and in-app UI, the previous extruded letter-L mark has been replaced with a new "chip cube" mark.

- **Purpose**: the old mark mainly conveyed the LCSC initial and a sense of depth, but did not directly express the part library, 3D preview and EDA export; the new mark immediately suggests electronic components and three-dimensional models.
- **Composition**: the rounded blue tile stands for the LCSC part library, the white isometric cube represents 3D model preview, and the six leads on both sides symbolize electronic components and EDA export.
- **Style**: it keeps the brand blue and dark title lettering, using vector gradients and facet shading to stay clear in light and dark themes and from 16 to 256 px, matching the redesigned interface.
- **Scope**: the mark is used across the app and Windows EXE icon, title bar, sign-in page, Settings → About & Support, and both READMEs; the old extruded L mark is retired.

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

- **Interface and interaction**: a redesigned light/dark card UI; Settings is organized into Appearance & network, Logs & diagnostics, Help and About & support, with changes applied immediately and About & support opened on first launch; draggable download/preview divider; tray restore by double-click or context menu; centered order columns and a responsive detail preview image.
- **Download list**: enter C-numbers or import parts from the storefront, with automatic titles, brands, stock and reference prices; deduplicated appending, check/invert selection, cancellation and batch downloads.
- **LCSC storefront**: **product search, category filters, favorites, cart, orders** and **import to download list**; paging, cross-page selection, click-to-copy part numbers and image/description previews; mainland storefront in Chinese and LCSC International in English.
- **Five previews**: 3D models (WebGL), symbols, footprints, product photos and **in-app PDF datasheet preview** with paging, zoom, fit-to-width and save; aligned two-column parameter tables.
- **Export and 3D**: Altium Designer `.SchLib` / `.PcbLib` and KiCad 8 / 9 / 10 symbol and footprint libraries with merge, append and project-library import; usable 2D footprints remain available when a 3D model is missing.
- **Reliability and diagnostics**: network retries, task cancellation and stale-response filtering; log levels, diagnostic packaging and continued logging after clearing; settings, logs and caches live under `%LOCALAPPDATA%\LCSC3D\`.

## Sponsor and support

<p align="center">
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu"><img src="docs/images/readme/button-star-en.svg" height="32" alt="Star on GitHub"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues"><img src="docs/images/readme/button-feedback-en.svg" height="32" alt="Report an issue"></a>
  <a href="app/assets/branding/sponsor-qr.png"><img src="docs/images/readme/button-sponsor-en.svg" height="32" alt="Buy the author some Tokens~"></a>
</p>

<p align="center">
  <img src="app/assets/branding/sponsor-qr.png" width="360" alt="Alipay and WeChat Pay QR codes">
  <br>
  <sub>Thank you for supporting LCSC3D! · Alipay / WeChat Pay<br>You may also sponsor and support the original author directly. Many thanks to the original author for their work: <a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## Quick start

Download and run `LCSC3D.exe` (Windows 10 / 11 x64). Downloads, the storefront and online previews require internet access; 3D preview requires a WebGL-capable graphics driver. See the [user guide (Chinese)](app/README.md) for usage and the [contribution guide](CONTRIBUTING.md) for source builds and release procedures.

## License and credits

Project code uses [AGPL-3.0-or-later](LICENSE). Upstream copyright belongs to [@Travelerrrrrr](https://github.com/Travelerrrrrr) and contributors. Symbols, footprints and models come from the [JLCEDA Official Library](https://lceda.cn/) and [EasyEDA Official Library](https://easyeda.com/); the software license does not replace the component data's own copyright or usage terms. Report issues through [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues).