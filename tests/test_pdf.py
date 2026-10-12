import tempfile
import unittest
from pathlib import Path

from loopkite_rag import KnowledgeBase
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


class PDFTest(unittest.TestCase):
    def test_physical_page_number_survives_blank_page(self):
        writer = PdfWriter()
        writer.add_blank_page(240, 300)
        page = writer.add_blank_page(240, 300)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        fonts = DictionaryObject({NameObject("/F1"): font})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 10 150 Td (LoopKite source) Tj ET")
        page[NameObject("/Contents")] = stream
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.pdf"
            writer.write(path)
            kb = KnowledgeBase()
            kb.add_document(path)
            self.assertEqual(kb.search("source")[0].chunk.citation, "sample.pdf#p2:0")
