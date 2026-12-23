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

**A portable Windows part-library tool for hardware and PCB design.** Find parts through the LCSC storefront or by C-number, preview symbols, footprints, 3D models, product photos and PDF datasheets, and batch-export Altium Designer / KiCad / Cadence libraries with STEP / OBJ / PDF files and an Excel BOM.

Built-in footprint geometry and IPC-7351 checks, 3D model verification, and embedded PDF datasheet review; the AI service page in Settings is a reserved placeholder and is not developed yet.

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

<p align="center">
  <img src="docs/images/readme/symbol-split.png" width="49%" alt="Symbol split dialog with All IO, unit filtering and pin aliases">
  <img src="docs/images/readme/complete-symbol-unit.png" width="49%" alt="Complete symbol unit dialog when Symbol split is unchecked">
</p>

<p align="center"><sub>Symbol split and Complete symbol unit: filter by unit, rename pins and append aliases while keeping the original name.</sub></p>

<p align="center">
  <img src="docs/images/readme/dark-workspace.png" width="49%" alt="Dark theme workspace with white AD-style symbol preview">
  <img src="docs/images/readme/cadence-export.png" width="49%" alt="Cadence export options and no-installation message">
</p>

<p align="center"><sub>The dark theme keeps the original symbol preview colors; Cadence versions are detected automatically with a fallback notice when not installed.</sub></p>

## Key features

- **Parts and downloads**: enter C-numbers or import from the storefront, with automatic titles, brands, stock and reference prices; select, invert, preview, cancel and batch-download. Download lists, checks and results are saved and restored on restart; the default export folder is `LC-Lib CT Downloads` next to the portable EXE, organizing libraries, PDFs and BOM files into `Library`, `PDF` and `BOM` subfolders.
- **LCSC storefront**: covers **product search, category filters, favorites, cart and orders**, plus **import to download list**; includes native sign-in, paging, cross-page selection, product previews, and Chinese CNY / English LCSC International routing.
- **Previews and symbol split**: preview symbols, footprints, 3D models, product photos and embedded PDF datasheets; symbol and footprint canvases provide adaptive grids with show/hide toggles, with symbol preview opened by default; merged view links pin and pad highlighting; symbols can be split into units by pin prefix or function with pin aliases, while All IO stays pinned and cannot be deleted or merged.
- **Checks and datasheet review**: footprint geometry and IPC-7351 checks, 3D model size / alignment verification, and embedded PDF datasheet review; candidate dimensions require manual confirmation before saving a baseline.
- **Library export**: Altium Designer, KiCad 8 / 9 / 10, Cadence OrCAD `.olb` and Allegro footprint libraries, with merge, append, project-library import and STEP logo removal, plus optional Excel BOM export with completed descriptions, black-on-white headers and vertically centered cells.
- **Interface and settings**: light / dark themes, a dedicated settings hub, a draggable download/preview splitter, system tray support and log diagnostics; Download progress fades out to an idle state after completion and reappears when a new task starts.

## Quick start

Download and run `LC-Lib.Conversion.Tools.exe`, or extract `LC-Lib.Conversion.Tools-directory.zip` and run the executable inside (Windows 10 / 11 x64).

The single-file EXE supports self-updating; downloads, the storefront and online previews require internet access, and 3D / symbol / footprint previews require the system Microsoft Edge WebView2 runtime. See the [user guide (Chinese)](app/README.md) for usage and the [contribution guide](CONTRIBUTING.md) for source builds and release procedures.

## Sponsor and support

<p align="center">
  <img src="app/assets/branding/sponsor-qr.png" width="360" alt="Alipay and WeChat Pay QR codes">
  <br><br>
  <a href="app/assets/branding/sponsor-qr.png"><img src="docs/images/readme/button-sponsor-en.svg" height="32" alt="Buy the author some Tokens~"></a>
  <br><br>
  <sub>Thank you for supporting LC-Lib Conversion Tools! · Alipay / WeChat Pay<br>You may also sponsor and support the original author directly. Many thanks to the original author for their work: <a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## License and credits

Project code uses [AGPL-3.0-or-later](LICENSE). Upstream copyright belongs to [@Travelerrrrrr](https://github.com/Travelerrrrrr) and contributors. Symbols, footprints, models and storefront data come from the [JLCEDA Official Library](https://lceda.cn/), [EasyEDA Official Library](https://easyeda.com/) and LCSC / LCSC International; the software license does not replace the component data's own copyright or usage terms. This project is not affiliated with those platforms or EDA vendors; see [Trademarks, non-affiliation and third-party data](TRADEMARKS.md) and [third-party notices](app/licenses/THIRD-PARTY.md). Report issues through [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues).