import io
import os
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from docx import Document
from PIL import Image, ImageDraw, ImageFont

from app import pdf_reader
from app.documents import parse_document


def pages(monkeypatch, *texts):
    items = [SimpleNamespace(extract_text=lambda t=t:t) for t in texts]
    monkeypatch.setattr(pdf_reader.pdfplumber, 'open', lambda _:nullcontext(SimpleNamespace(pages=items)))
    return parse_document('terms.pdf', b'pdf', 'contract')


def test_page_break_footer_and_appendix(monkeypatch):
    doc = pages(monkeypatch,
        'Договор № 827\n1.2.3 Поставщик отгружает товар\nСтраница 1 из 2',
        'Договор № 827\nв течение 30 дней.\nПриложение № 1\n1. Партия товара.\nСтраница 2 из 2')
    first, heading, item = doc['clauses']
    assert first['text']=='1.2.3 Поставщик отгружает товар в течение 30 дней.'
    assert (first['page'],first['page_end']) == (1,2)
    assert item['section']==heading['text']=='Приложение № 1'
    assert doc['warnings']


def test_repeated_obligations_stay(monkeypatch):
    doc = pages(monkeypatch,'1. Срок оплаты 40 дней.\n2. Текст.\n1',
                '1. Срок оплаты 40 дней.\n3. Другой текст.\n2')
    assert doc['text'].count('Срок оплаты')==2


def test_mixed_scan_and_text(monkeypatch):
    monkeypatch.setattr(pdf_reader,'recognize',lambda page,n:'2. Сумма 45 000 рублей.')
    doc = pages(monkeypatch,'1. Предмет договора поставки.','')
    assert doc['clauses'][1]['location']=='OCR'
    assert 'Стр. 2' in doc['warnings'][0]
    monkeypatch.setattr(pdf_reader,'recognize',lambda page,n:'')
    with pytest.raises(ValueError,match='Страница 2'):
        pages(monkeypatch,'1. Предмет договора поставки.','')


def test_docx_numbering_and_table():
    d=Document()
    d.add_paragraph('Товар',style='List Number')
    d.add_paragraph('Цена',style='List Number')
    d.add_paragraph('Приложение № 2')
    row=d.add_table(rows=1,cols=2).rows[0]
    row.cells[0].text='Монитор'
    row.cells[1].text='2000'
    buf=io.BytesIO()
    d.save(buf)
    doc=parse_document('a.docx',buf.getvalue(),'contract')
    assert doc['text'].startswith('1. Товар\n2. Цена')
    assert doc['clauses'][-1]['location']=='табл. 1, строка 1'
    assert doc['clauses'][-1]['section']=='Приложение № 2'


@pytest.mark.parametrize('name',['a.pdf','a.docx'])
def test_bad_files(name):
    with pytest.raises(ValueError,match='прочитать'):
        parse_document(name,b'bad file','contract')


@pytest.mark.skipif(os.environ.get('PUNKT_TEST_OCR')!='1',reason='Requires local Russian OCR')
def test_real_scan():
    im=Image.new('RGB',(1500,600),'white')
    ImageDraw.Draw(im).text((70,100),'3.2. Срок поставки 30 дней.',fill='black',font=ImageFont.truetype('arial.ttf' if os.name=='nt' else 'DejaVuSans.ttf',60))
    buf=io.BytesIO()
    im.save(buf,format='PDF',resolution=150)
    doc=parse_document('scan.pdf',buf.getvalue(),'contract')
    assert 'Срок поставки 30 дней' in doc['text']
    assert doc['warnings'] and doc['clauses'][0]['page']==1


def test_pdf_table_preserves_order_without_duplicate_text():
    stream = b"""10 100 180 60 re S 10 130 m 190 130 l S 100 100 m 100 160 l S
BT /F 10 Tf 20 180 Td (Header) Tj ET
BT /F 10 Tf 20 140 Td (Item) Tj 90 0 Td (Price) Tj ET
BT /F 10 Tf 20 110 Td (Monitor) Tj 90 0 Td (40000) Tj ET
BT /F 10 Tf 20 70 Td (Footer) Tj ET"""
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R /Resources << /Font << /F 5 0 R >> >> >>',
        b'<< /Length %d >>\nstream\n'%len(stream)+stream+b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    data = b'%PDF-1.4\n'
    offsets = []
    for index, obj in enumerate(objects,1):
        offsets.append(len(data))
        data += b'%d 0 obj\n'%index+obj+b'\nendobj\n'
    start = len(data)
    data += b'xref\n0 6\n0000000000 65535 f \n'
    data += b''.join(b'%010d 00000 n \n'%offset for offset in offsets)
    data += b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF'%start
    doc = parse_document('table.pdf',data,'specification')
    assert doc['text'].splitlines()==['Header','Item | Price','Monitor | 40000','Footer']
    assert doc['clauses'][2]['location']=='табл. 1, строка 2'


def test_ocr_continuation_and_uncertain_percent_keep_original(monkeypatch):
    scan=('1. Поставщик направляет условия к\nспецификации 1.\n2. Срок передачи 4 дня.\n'
          'З. Аванс составляет 200/0 от цены.\n4. Оплата по счёту 200/01.')
    monkeypatch.setattr(pdf_reader,'recognize',lambda page,n:scan)
    doc=pages(monkeypatch,'')
    assert len(doc['clauses'])==4 and doc['clauses'][0]['text'].endswith('к спецификации 1.')
    assert '200/0' in doc['clauses'][2]['text']
    assert doc['clauses'][2]['ocr_warning']
    assert 'ocr_warning' not in doc['clauses'][3]
    assert not any(c.get('ocr_warning') for c in pages(monkeypatch,scan)['clauses'])
