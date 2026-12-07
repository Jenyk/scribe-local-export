"""Small synthetic tests; no personal Kindle files required."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import fitz
import colorsoft

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 400"><path d="M 40 40 L 160 160" stroke="#F47DB6" stroke-width="8" fill="none"/></svg>'


class ColorsoftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.patcher = patch.object(colorsoft, 'MAP_FILE', self.root / 'mapping.json')
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def fixture(self, pages):
        source = self.root / 'Example.PDF'
        with fitz.open() as pdf:
            for i in range(pages):
                pdf.new_page(width=300,height=400).insert_text((20,20),str(i+1))
            pdf.save(source)
        notebooks = self.root / '.notebooks'
        folder = notebooks / 'arbitrary123!!PDOC!!PDOC!!notebook'
        folder.mkdir(parents=True)
        (folder / 'nbk').write_bytes(b'test placeholder')
        (source.with_suffix('.sdr') / 'arbitrary123!!PDOC').mkdir(parents=True)
        recs = colorsoft.discover(self.root, notebooks)
        self.assertEqual(len(recs),1)
        return recs[0]

    def test_native_single_page(self):
        rec = self.fixture(1)
        with patch.object(colorsoft, 'ink_sections', return_value=iter([{'id':'one','svg':SVG}])):
            self.assertEqual(colorsoft.plan(rec)[1][0]['page'],1)
        with patch.object(colorsoft, 'ink_sections', return_value=iter([{'id':'one','svg':SVG}])):
            out = self.root/'out.pdf'; colorsoft.export(rec,out)
        with fitz.open(out) as pdf, fitz.open(rec['source']) as original:
            self.assertEqual(len(pdf),1)
            self.assertNotEqual(pdf[0].get_pixmap().samples,original[0].get_pixmap().samples)

    def test_multpage_requires_mapping(self):
        rec = self.fixture(3); out = self.root/'out.pdf'
        with patch.object(colorsoft,'ink_sections',return_value=iter([{'id':'one','svg':SVG}])):
            with self.assertRaises(colorsoft.MappingRequired):
                colorsoft.export(rec,out)
        self.assertFalse(out.exists())
        colorsoft.save_map({rec['asin']:{'one':2}})
        with patch.object(colorsoft,'ink_sections',return_value=iter([{'id':'one','svg':SVG}])):
            colorsoft.export(rec,out)
        with fitz.open(out) as pdf, fitz.open(rec['source']) as original:
            self.assertEqual([i+1 for i in range(3) if pdf[i].get_pixmap().samples != original[i].get_pixmap().samples],[2])

    def test_quicknotes(self):
        self.assertTrue(colorsoft.standalone_name('QUICKNOTES!!notebook'))
        self.assertTrue(colorsoft.standalone_name('12345678-1234-1234-1234-123456789abc'))
        self.assertFalse(colorsoft.standalone_name('1234!!PDOC!!notebook'))


if __name__ == '__main__':
    unittest.main()
