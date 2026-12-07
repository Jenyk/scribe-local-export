"""Local discovery and safe page mapping for newer Scribe notebooks.

The notebook section IDs are not necessarily document positions. Never use
last-read position as an annotation anchor. For missing anchors, ask once per
section and persist the choice locally. Original YJR pipeline is unchanged.
"""
from pathlib import Path
import hashlib
import json
import logging
import re
import tempfile
from functools import lru_cache

log = logging.getLogger(__name__)
MAP_FILE = Path(__file__).resolve().parent / 'page_mappings.json'


def standalone_name(name):
    return name.upper() == 'QUICKNOTES!!NOTEBOOK' or bool(re.fullmatch(
        r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', name, re.I))


def file_key(path):
    p = Path(path)
    s = p.stat()
    return str(p.resolve()), s.st_size, s.st_mtime_ns


@lru_cache(maxsize=256)
def kfx_ids(key):
    from kfxlib.yj_book import YJ_Book
    try:
        book = YJ_Book(key[0])
        book.decode_book(pure=True, skip_consistency_check=True)
        return tuple(str(v) for n in ('ASIN', 'content_id')
                     if (v := book.get_metadata_value(n)))
    except Exception as exc:
        log.debug('Could not read KFX identity: %s', exc)
        return ()


def discover(docs, notebooks, name_filter=None, legacy=()):
    """Find PDF/KFX files by SDR relationship and embedded content identity."""
    docs, notebooks = Path(docs), Path(notebooks)
    if not docs.is_dir() or not notebooks.is_dir():
        return []
    nb_index = {}
    for p in notebooks.iterdir():
        if p.is_dir() and (p / 'nbk').is_file() and '!!PDOC' in p.name.upper():
            nb_index.setdefault(p.name.split('!!')[0].casefold(), []).append(p)
    if not nb_index:
        return []
    legacy_paths = {Path(r['kfx_path']).resolve() for r in legacy}
    result = []
    for p in sorted(docs.rglob('*')):
        if not p.is_file() or p.suffix.lower() not in ('.pdf', '.kfx'):
            continue
        if any(x.lower().endswith('.sdr') or x.lower() in ('.cache', '.notebooks', 'dictionaries')
               for x in p.relative_to(docs).parts[:-1]):
            continue
        if p.resolve() in legacy_paths:
            continue
        if name_filter and name_filter.casefold() not in p.stem.casefold():
            continue
        sdr = p.with_suffix('.sdr')
        if not sdr.is_dir():
            sdr = next((q for q in p.parent.iterdir() if q.is_dir() and q.name.casefold() in (p.stem.casefold()+'.sdr', p.name.casefold()+'.sdr')), Path(str(p)+'.sdr'))
        ids = []
        if sdr.is_dir():
            ids.extend(q.name.split('!!')[0].removeprefix('kpp_')
                       for q in sorted(sdr.iterdir()) if q.is_dir() and '!!PDOC' in q.name.upper())
        # Original sideloaded KFX and device-converted copy may each have ink.
        if p.suffix.lower() == '.kfx':
            ids = list(kfx_ids(file_key(p))) + ids
        ids.extend(re.findall(r'_([A-Fa-f0-9]{32})(?:$|\.)', p.stem))
        matched = list(dict.fromkeys(q for i in ids for q in nb_index.get(i.casefold(), [])))
        if not matched:
            continue
        stable = hashlib.sha256((p.suffix.lower() + ':' + matched[0].name.split('!!')[0].casefold()).encode()).hexdigest()[:24]
        result.append(dict(name=p.stem, asin=stable, yjr=p, notebook=matched[0],
                           notebooks=matched, kfx_path=str(p), cache_path=None,
                           colorsoft=True, source=p))
    return result


@lru_cache(maxsize=3)
def _base_pdf(key):
    import scribe_annotate as sa
    p = Path(key[0])
    return p.read_bytes() if p.suffix.lower() == '.pdf' else sa.reconstruct_pdf_from_kfx(p)


def base_pdf(rec):
    return _base_pdf(file_key(rec['source']))


def load_map():
    if not MAP_FILE.exists():
        return {}
    return json.loads(MAP_FILE.read_text(encoding='utf-8'))


def save_map(values):
    MAP_FILE.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=MAP_FILE.parent, delete=False) as f:
        json.dump(values, f, indent=2, sort_keys=True)
        tmp = Path(f.name)
    tmp.replace(MAP_FILE)


@lru_cache(maxsize=64)
def _ink(key):
    from scribe_annotate import decode_notebook_to_svgs
    from lxml import etree
    result = []
    for note_id, data in decode_notebook_to_svgs(Path(key[0]).parent).items():
        root = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))
        # Ignore empty canvases and templates; only export handwriting sections.
        if not any(el.tag.rsplit('}', 1)[-1] in ('path', 'image', 'polyline', 'polygon', 'circle', 'ellipse', 'rect', 'line') for el in root.iter()):
            continue
        result.append((note_id, data))
    return result


def ink_sections(rec):
    seen = set()
    for nb in rec['notebooks']:
        for note_id, svg in _ink(file_key(nb / 'nbk')):
            # Exact duplicates can occur in two copies; compare the drawn SVG,
            # ignoring generated IDs that do not change the visual paths.
            normalized = re.sub(rb'\bid="[^"]*"', b'', svg)
            digest = hashlib.sha256(normalized).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            yield dict(id=nb.name + '/' + note_id, svg=svg)


def plan(rec):
    import fitz
    with fitz.open('pdf', base_pdf(rec)) as doc:
        count = len(doc)
    mapping = load_map().get(rec['asin'], {})
    sections = []
    for ink in ink_sections(rec):
        page = mapping.get(ink['id'], 1 if count == 1 else None)
        if type(page) is not int or not 0 <= page <= count:
            page = None
        sections.append(dict(ink, page=page))
    return count, sections


def cache_key(rec):
    parts = [file_key(rec['source'])] + [file_key(n / 'nbk') for n in rec['notebooks']]
    return hashlib.sha256(repr((parts, load_map().get(rec['asin'], {}), 'colorsoft-v1')).encode()).hexdigest()


class MappingRequired(RuntimeError):
    pass


def export(rec, output, progress_callback=None):
    import fitz
    import cairosvg
    from scribe_annotate import _svg_canvas_size, _overlay_rect
    count, sections = plan(rec)
    if any(s['page'] is None for s in sections):
        raise MappingRequired('Page assignment required for this multi-page document. Open it in the web interface to assign the ink sections once.')
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    records = []
    with fitz.open('pdf', base_pdf(rec)) as doc:
        for i, s in enumerate(sections):
            if progress_callback:
                progress_callback(i + 1, len(sections))
            if s['page'] == 0:
                continue
            page = doc[s['page'] - 1]
            w, h = _svg_canvas_size(s['svg'])
            target = _overlay_rect(page.rect, w / h)
            with fitz.open('pdf', cairosvg.svg2pdf(bytestring=s['svg'])) as ink:
                # PyMuPDF page coordinates are unrotated; preserve page rotation.
                page.show_pdf_page(target * page.derotation_matrix, ink, 0,
                                   overlay=True, keep_proportion=False, rotate=page.rotation)
            records.append(dict(page_index=s['page']-1, page_number=s['page'], page_title='',
                                pid=None, note_id=s['id']))
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            f = Path(tmp) / 'out.pdf'
            doc.save(str(f), garbage=4, deflate=True)
            f.replace(output)
    return records
