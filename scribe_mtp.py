"""
scribe_mtp.py — Sync annotation data from a USB-connected Kindle Scribe via
Windows Shell COM (MTP).

Copies the needed files (.sdr, .kfx, PDOC notebooks, standalone notebooks)
from the device to a local staging directory, mirroring the device structure.

Uses Shell.Application COM API — works with the native Windows MTP driver,
no libusb or pyusb needed.
"""

import logging
import os
import re
import time
from pathlib import Path

log = logging.getLogger(__name__)

ASIN_RE = re.compile(r'_([A-F0-9]{32})')
UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')

COPY_FLAGS = 16 | 4 | 1024  # yes-to-all, no progress dialog, no error UI


def _get_shell():
    import win32com.client
    return win32com.client.Dispatch('Shell.Application')


def find_kindle_scribe():
    """Find a connected Kindle Scribe. Returns (shell_item, name) or (None, None)."""
    shell = _get_shell()
    this_pc = shell.NameSpace(17)
    for item in this_pc.Items():
        name = item.Name.lower()
        if 'kindle' in name and 'scribe' in name:
            return item, item.Name
    for item in this_pc.Items():
        if 'kindle' in item.Name.lower():
            return item, item.Name
    return None, None


def _find_child(folder, name):
    """Find a child item by exact name."""
    for item in folder.Items():
        if item.Name == name:
            return item
    return None


def _copy_item_to(shell, item, dest_dir, timeout=120):
    """Copy a Shell item (file or folder) to a local directory via MTP.
    Returns True on success.
    """
    dest_dir = os.path.abspath(dest_dir)
    os.makedirs(dest_dir, exist_ok=True)
    dest_path = os.path.join(dest_dir, item.Name)

    # Skip if already exists with content
    if item.IsFolder:
        if os.path.isdir(dest_path) and os.listdir(dest_path):
            return True
    else:
        if os.path.isfile(dest_path) and os.path.getsize(dest_path) > 0:
            return True

    # Shell CopyHere silently fails when the destination path exceeds
    # Windows MAX_PATH (260 chars) — long document names hit this easily.
    # Stage such files via a short temp directory, then move them into
    # place with long-path-aware Python file operations.
    if not item.IsFolder and len(dest_path) >= 250:
        return _copy_file_via_short_dir(shell, item, dest_path, timeout)

    dest_ns = shell.NameSpace(dest_dir)
    if dest_ns is None:
        log.error(f"Shell.NameSpace returned None for {dest_dir}")
        return False

    dest_ns.CopyHere(item, COPY_FLAGS)

    # MTP copy is async — wait for completion
    for _ in range(timeout * 2):
        if item.IsFolder:
            if os.path.isdir(dest_path) and os.listdir(dest_path):
                return True
        else:
            if os.path.isfile(dest_path) and os.path.getsize(dest_path) > 0:
                return True
        time.sleep(0.5)

    log.warning(f"Timeout waiting for copy of {item.Name}")
    return False


def _copy_file_via_short_dir(shell, item, dest_path, timeout=120):
    """Copy a file whose final path exceeds MAX_PATH: CopyHere into a short
    temp directory (the Shell names the file itself, so only the directory
    prefix matters), then move it to dest_path with a \\\\?\\ long path.
    """
    import shutil
    import tempfile

    tmpdir = tempfile.mkdtemp(prefix='mtp_')
    try:
        tmp_path = os.path.join(tmpdir, item.Name)
        tmp_ns = shell.NameSpace(tmpdir)
        if tmp_ns is None:
            log.error(f"Shell.NameSpace returned None for {tmpdir}")
            return False

        tmp_ns.CopyHere(item, COPY_FLAGS)

        # Wait for the copy to complete: size > 0 and stable across polls.
        last_size = -1
        for _ in range(timeout * 2):
            if os.path.isfile(tmp_path):
                size = os.path.getsize(tmp_path)
                if size > 0 and size == last_size:
                    break
                last_size = size
            time.sleep(0.5)
        else:
            log.warning(f"Timeout waiting for copy of {item.Name}")
            return False

        long_dest = '\\\\?\\' + os.path.abspath(dest_path)
        shutil.move(tmp_path, long_dest)
        return True
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def sync_from_device(staging_dir, name_filter=None, include_standalone_notebooks=False,
                     include_screenshots=False, progress_callback=None):
    """Sync annotation data from connected Kindle Scribe to local staging directory.

    Copies:
    - .sdr folders (contain .yjr annotation files)
    - .kfx files (for PID mapping)
    - PDOC notebooks (annotation overlay data for the matched documents)
    - Optionally: standalone UUID notebooks (+ their thumbnails)
    - Optionally: screenshots

    Args:
        staging_dir: Local directory to stage files into (mirrors device structure)
        name_filter: Only sync documents whose name contains this string
        include_standalone_notebooks: Also sync standalone (UUID) notebooks
        include_screenshots: Also sync device screenshots
        progress_callback: Called with (message, current, total)

    Returns dict with keys: yjr_dir, notebooks_dir, synced_docs, synced_notebooks,
    synced_screenshots
    """
    shell = _get_shell()

    # Find device
    scribe, device_name = find_kindle_scribe()
    if not scribe:
        raise RuntimeError(
            "No Kindle Scribe found. Is it connected via USB and in "
            "file-transfer mode (i.e. you haven't tapped Disconnect on the device)?")
    log.info(f"Found device: {device_name}")

    # Navigate to Internal Storage
    internal = _find_child(scribe.GetFolder, 'Internal Storage')
    if not internal:
        raise RuntimeError("Cannot access Internal Storage on the device")

    notebooks_folder = _find_child(internal.GetFolder, '.notebooks')
    documents_folder = _find_child(internal.GetFolder, 'documents')

    if not notebooks_folder:
        raise RuntimeError("No .notebooks/ found on device")
    if not documents_folder:
        raise RuntimeError("No documents/ found on device")

    staging = Path(staging_dir)
    docs_staging = staging / 'documents'
    nb_staging = staging / '.notebooks'

    # Stage file-by-file, rather than relying on asynchronous folder copies.
    # Colorsoft uses both ordinary filenames and device-generated identifiers.
    import shutil
    import tempfile

    def copy_fresh(item, dest):
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        # Always refresh mutable files. Stage into a short empty folder so
        # Shell cannot silently keep a stale destination or truncate long paths.
        try:
            expected = int(item.Size)
        except (TypeError, ValueError, AttributeError):
            expected = None
        if expected == 0 and item.Name in ('actions.log', 'nbk-journal'):
            (dest / item.Name).write_bytes(b'')
            return True
        if expected == 0:
            expected = None  # Some Shell providers return zero for unknown sizes.
        with tempfile.TemporaryDirectory(prefix='mtp_') as tmp:
            ns = shell.NameSpace(tmp)
            if ns is None:
                raise RuntimeError('Cannot open temporary MTP folder')
            ns.CopyHere(item, COPY_FLAGS)
            src = Path(tmp) / item.Name
            last, stable = -1, 0
            for _ in range(240):
                if src.is_file():
                    size = src.stat().st_size
                    stable = stable + 1 if size == last else 0
                    last = size
                    if size > 0 and stable >= 2 and (expected is None or size == expected):
                        target = dest / item.Name
                        pending = target.with_name(target.name + '.sync-tmp')
                        shutil.copyfile(src, pending)
                        os.replace(pending, target)
                        return True
                time.sleep(.5)
        raise RuntimeError(f'MTP copy did not complete: {item.Name}')

    skip_dirs = {'dictionaries', '.cache', '.kindle', '.backups', 'clipboard'}

    def walk(folder, dest, depth=0):
        if depth > 12:
            return
        for item in folder.GetFolder.Items():
            name = item.Name
            lower = name.lower()
            if item.IsFolder:
                if lower not in skip_dirs and not lower.endswith('.sdr'):
                    yield from walk(item, dest / name, depth + 1)
            elif lower.endswith(('.kfx', '.pdf')) and (not name_filter or name_filter.casefold() in lower):
                yield item, folder, dest

    def copy_sidecar(folder, dest, depth=0):
        if depth > 8:
            return
        for item in folder.GetFolder.Items():
            if item.IsFolder:
                if item.Name.lower() not in ('assets', 'data', 'res', '.cache'):
                    copy_sidecar(item, dest / item.Name, depth + 1)
            elif item.Name.lower().endswith(('.yjr', '.yjf')) or item.Name in ('book.kdf', 'ManifestFile'):
                copy_fresh(item, dest)
        # Preserve empty directory names used to associate notebooks.
        dest.mkdir(parents=True, exist_ok=True)

    doc_items = list(walk(documents_folder, docs_staging))
    synced_asins = set()
    for i, (item, folder, dest) in enumerate(doc_items):
        if progress_callback:
            progress_callback(f'Copying {item.Name}', i, len(doc_items))
        copy_fresh(item, dest)
        stem = Path(item.Name).stem.casefold()
        for sibling in folder.GetFolder.Items():
            sid = ASIN_RE.search(sibling.Name)
            did = ASIN_RE.search(item.Name)
            legacy_match = bool(sid and did and sid.group(1) == did.group(1) and sibling.Name.lower().endswith('.sdr'))
            if sibling.IsFolder and (sibling.Name.casefold() in (stem + '.sdr', item.Name.casefold() + '.sdr') or legacy_match):
                copy_sidecar(sibling, dest / sibling.Name)
        synced_asins.add(str(dest / item.Name))

    pdoc_copied = standalone_copied = 0
    for item in notebooks_folder.GetFolder.Items():
        if not item.IsFolder:
            continue
        pdoc = '!!PDOC' in item.Name.upper()
        standalone = bool(UUID_RE.fullmatch(item.Name.lower()) or item.Name.upper() == 'QUICKNOTES!!NOTEBOOK')
        if not pdoc and not (standalone and include_standalone_notebooks):
            continue
        nbk = _find_child(item.GetFolder, 'nbk')
        if nbk is None:
            continue
        if progress_callback:
            progress_callback(f'Copying notebook {item.Name[:20]}', 0, 0)
        for child in item.GetFolder.Items():
            if not child.IsFolder and child.Name in ('nbk', 'nbk-journal', 'actions.log', 'metadata.json'):
                copy_fresh(child, nb_staging / item.Name)
        if pdoc:
            pdoc_copied += 1
        else:
            standalone_copied += 1

    if include_standalone_notebooks:
        thumbs = _find_child(notebooks_folder.GetFolder, 'thumbnails')
        if thumbs:
            for item in thumbs.GetFolder.Items():
                if not item.IsFolder and item.Name.lower().endswith('.png'):
                    copy_fresh(item, nb_staging / 'thumbnails')

    # Phase 4: Optionally copy screenshots
    screenshots_copied = 0
    if include_screenshots:
        shots = _find_child(internal.GetFolder, 'screenshots')
        if shots:
            if progress_callback:
                progress_callback("Copying screenshots...", 0, 0)
            ss_staging = str(staging / 'screenshots')
            for item in shots.GetFolder.Items():
                if item.IsFolder:
                    continue
                if not item.Name.lower().endswith(('.png', '.jpg', '.jpeg')):
                    continue
                if _copy_item_to(shell, item, ss_staging):
                    screenshots_copied += 1
            log.info(f"Synced {screenshots_copied} screenshot(s)")

    if progress_callback:
        progress_callback("Sync complete", 1, 1)

    # Return the staging directories in the same format resolve_scribe_dir uses
    yjr_dir = str(docs_staging)
    notebooks_dir = str(nb_staging)

    log.info(f"Sync complete: {len(synced_asins)} docs, {pdoc_copied} PDOC notebooks, "
             f"{standalone_copied} standalone notebooks")
    log.info(f"Staged to: {staging_dir}")

    return {
        'yjr_dir': yjr_dir,
        'notebooks_dir': notebooks_dir,
        'synced_docs': len(synced_asins),
        'synced_notebooks': standalone_copied,
        'synced_screenshots': screenshots_copied,
    }


if __name__ == '__main__':
    # Subprocess entry point used by server.py: Shell COM must not run on a
    # background thread of the Flask process (native crashes take the whole
    # server down), so the web UI runs the sync as an isolated process and
    # reads JSON progress lines from stdout.
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description='Sync from a Kindle Scribe')
    parser.add_argument('--staging')
    parser.add_argument('--filter', default=None)
    parser.add_argument('--include-notebooks', action='store_true')
    parser.add_argument('--include-screenshots', action='store_true')
    parser.add_argument('--json-progress', action='store_true',
                        help='Emit JSON progress lines on stdout')
    parser.add_argument('--detect', action='store_true',
                        help='Just report the connected device as JSON and exit')
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format='%(levelname)s: %(message)s')

    if args.detect:
        try:
            _, device_name = find_kindle_scribe()
        except Exception:
            device_name = None
        print(json.dumps({'device': device_name}), flush=True)
        sys.exit(0)

    if not args.staging:
        parser.error('--staging is required unless --detect is given')

    callback = None
    if args.json_progress:
        def callback(message, current, total):
            print(json.dumps({'progress': {
                'message': message, 'current': current, 'total': total}}),
                flush=True)

    try:
        result = sync_from_device(
            args.staging,
            name_filter=args.filter,
            include_standalone_notebooks=args.include_notebooks,
            include_screenshots=args.include_screenshots,
            progress_callback=callback,
        )
    except Exception as e:
        print(json.dumps({'error': str(e)}), flush=True)
        sys.exit(1)
    print(json.dumps({'result': result}), flush=True)
