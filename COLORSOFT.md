# Colorsoft compatibility preview

This source distribution is based on the supplied checkout/archive of [Jenyk/scribe-local-export](https://github.com/Jenyk/scribe-local-export). It retains the original GPL-3.0 license, web interface, CLI, and vendored kfxlib. It is an independent local modification, not an official release or published fork. The precise upstream commit hash was not included in the original ZIP.

## Windows installation

Extract the complete project into a new directory, alongside your old installation. Do not copy it over your existing backup or Kindle. You can reuse the Python installation and Cairo/GTK runtime you already set up. Recommended Python: 3.11–3.13; the SQLite keyword-argument fix is included for newer Python releases, but Python 3.15 has not been tested end-to-end here.

In PowerShell, from the extracted project directory:

```powershell
python -m pip install -r requirements.txt
```

```powershell
python server.py
```

Open http://127.0.0.1:7070. Close Calibre before attempting USB sync. For a read-only backup test, instead launch:

```powershell
python server.py --staging "D:\ScribeBackup"
```

Replace that example directory with your own backup location. You do not need Calibre or KFX conversion for native PDFs. Clicking Sync from the web app copies files into the selected staging directory; use the default staging folder for live syncing rather than a valuable original backup.

## What's new

- Discover native PDF and KFX documents with associated PDOC notebooks, even if names have no ASIN suffix. KFX metadata supplies embedded IDs; SDR subdirectories provide device-converted IDs. Multiple notebooks may be associated with the same document.
- Recognize standalone UUID notebooks and Quick Notes; original naming/renaming UI retained.
- Include color palette V5 (pink pen #F47DB6), original highlighter opacity, thickness and brush support, Shader 29% opacity per individual stroke with accumulation at intersections.
- Retain Python SQLite `timeout=` fix and explicitly require BeautifulSoup4.
- USB sync stages relevant files individually and refreshes mutable ink files rather than skipping previously copied files. It does not write to the Kindle. Staging is additive; deleted device files may remain locally until you start a fresh staging directory.
- Cache keys include ink changes and saved mappings.

## Page mapping — deliberately conservative

The original YJR mapping still works through the legacy code path when the expected annotation records exist. For new-format documents, one-page PDFs are mapped automatically. For a multi-page document without verified anchors, the app displays the non-empty ink sections and original PDF page previews. Choose a page for each section, or **Skip** an obsolete or duplicate section. Click **Save and export**. Choices persist in `page_mappings.json` (not shipped); use **Assign pages** to revise them. A new section needs another assignment. Never infer the annotation page solely from last-read metadata. If two versions of the document contain different ink, choose explicitly which should be included; exact SVG duplicates are suppressed but nonidentical versions are not merged or deduplicated semantically.

The CLI (`python scribe_annotate.py --scribe-dir ... --all`) uses the same saved mappings; it reports an error for unresolved mappings rather than producing a misleading PDF. The legacy `--save-annotations` PNG option is not implemented for the new-format branch. New-format PDF overlay uses the established centered aspect-preserving canvas alignment and keeps the original page bounds; off-page ink may be clipped. Standalone notebooks use the original raster notebook converter; annotated document overlays use SVG-to-PDF vectors. Reflowable books, password-protected PDFs, arbitrary shape/text layers and every possible Colorsoft firmware are not validated.

## Validation and limitations

Core conversion tested in a Linux Python environment using the supplied backups (not included here): 7-page KFX with confirmed mappings on pages 1 and 5, 1-page native PDF, 1-page Quick Notes and 5-page calibration notebook. Rendered comparisons verified that the expected pages changed and other KFX pages did not. The native PDF and KFX color overlays were visually inspected. Some newer notebook metadata still produces kfxlib warnings; these did not prevent tested export. RGB values and opacity are estimated, not official Amazon values; ID 9 looks pink in the calibration but the original native highlight was described as purple. Highlighter transparency remains the original 20% and its overlaps are not separately calibrated.

The Windows MTP changes require real-device testing; the environment here has no USB access or Flask installed. Python files compile and embedded JS passes a syntax check, but full web/USB execution has not been validated. Older models were not regression-tested on hardware. If USB sync fails, manual backup plus `--staging` remains the reliable recovery route. No changes were made to the original repository or pushed remotely.

Run the synthetic tests from the project directory:

```powershell
python -m unittest discover -s tests -v
```

The package includes source only, not your personal documents, backups, logs, mapping records or cache. Original license and credits are in `LICENSE` and `README.md`.
