"""Local PDF extraction. Keep the physical source of each text block."""
import io
import os
import re
import subprocess
import tempfile
import threading
from collections import Counter
from pathlib import Path

import pdfplumber
from pdfminer.pdfexceptions import PDFException
from pdfplumber.utils.exceptions import PdfminerException

# PDFium is not thread-safe, including across documents.
RENDER_LOCK = threading.Lock()
NUMBER = re.compile(r'^(?:(?:п(?:ункт)?\.?|§)\s*)?(?:\d+(?:\.\d+)*[.)]|\d+(?:\.\d+)+)\s+', re.I)
SECTION = re.compile(r'^(?:приложение|спецификация|раздел|глава|дополнительное соглашение)\b', re.I)
PAGENO = re.compile(r'^(?:стр(?:аница)?\.?\s*)?[-–—]?\s*\d{1,3}(?:\s*(?:из|/)\s*\d+)?\s*[-–—]?$', re.I)


def recognize(page, number):
    try:
        # Keep a bounded raster even for oversized paper.
        with RENDER_LOCK:
            image = page.to_image(resolution=min(240, 3000 * 72 / max(page.width, page.height))).original
        with tempfile.TemporaryDirectory(prefix='punkt-ocr-') as directory:
            path = Path(directory) / 'page.png'
            image.save(path)
            if os.name == 'nt':
                script = Path(__file__).with_name('windows-ocr.ps1').read_text('utf8')
                cmd = ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script]
            else:
                cmd = ['tesseract', str(path), 'stdout', '-l', 'rus+eng']
            output = subprocess.run(cmd, env=dict(os.environ, PUNKT_OCR_IMAGE=str(path)),
                capture_output=True, timeout=40, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            return output.stdout.decode('utf-8-sig').strip()
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        raise ValueError(f'Страница {number}. Не удалось запустить OCR. Проверьте русский пакет распознавания или загрузите текстовый PDF.') from exc


def page_lines(page, number, warnings):
    text = page.extract_text() or ''
    images = getattr(page, 'images', [])
    scan = any(i['width'] * i['height'] > page.width * page.height * .6 for i in images)
    if not text.strip() or (scan and len(text.strip()) < 50):
        text = recognize(page, number)
        if not text:
            raise ValueError(f'Страница {number}. OCR не нашёл текст. Проверьте скан или удалите пустую страницу.')
        warnings.append(f'Стр. {number} распознана через OCR. Сверьте даты, суммы и строки таблиц с оригиналом.')
        return [(s.strip(), 'OCR') for s in text.splitlines() if s.strip()]
    if scan:
        warnings.append(f'Стр. {number}. На странице есть крупное изображение. Извлечён только текстовый слой.')
    if '(cid:' in text or '\ufffd' in text or len(text.strip()) < 25:
        warnings.append(f'Стр. {number}. Мало текста или есть нечитаемые символы. Сверьте с оригиналом.')
    tables = [t for t in page.find_tables() if len(t.rows) >= 2 and len(t.columns) >= 2] if hasattr(page, 'find_tables') else []
    if not tables:
        return [(s.strip(), '') for s in text.splitlines() if s.strip()]
    entries = []
    for index, table in enumerate(tables, 1):
        for row, cells in enumerate(table.extract(), 1):
            values = [' '.join((cell or '').split()) for cell in cells]
            if any(values):
                entries.append((table.rows[row-1].bbox[1], ' | '.join(values), f'табл. {index}, строка {row}'))
    def outside(obj):
        if obj['object_type'] != 'char':
            return True
        x, y = (obj['x0']+obj['x1'])/2, (obj['top']+obj['bottom'])/2
        return not any(x0 <= x <= x1 and y0 <= y <= y1 for x0,y0,x1,y1 in (t.bbox for t in tables))
    for line in page.filter(outside).extract_text_lines(return_chars=False):
        entries.append((line['top'], line['text'].strip(), ''))
    return [(s, loc) for _,s,loc in sorted(entries, key=lambda item:item[0]) if s]


def read_pdf(data, warnings):
    pages = []
    size = 0
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > 40:
                raise ValueError('Лимит 40 страниц PDF')
            for n, page in enumerate(pdf.pages, 1):
                lines = page_lines(page, n, warnings)
                size += sum(len(s) for s,_ in lines)
                if size > 120000:
                    raise ValueError('Превышен лимит 120 000 символов')
                pages.append(lines)
    except (PDFException, PdfminerException) as exc:
        raise ValueError('Не удалось прочитать PDF. Проверьте файл и защиту паролем.') from exc

    def edge(lines, i):
        s, loc = lines[i]
        if loc or len(lines) < 3 or i not in (0, len(lines)-1) or NUMBER.match(s) or SECTION.match(s):
            return None
        if len(s) <= 100 and not s.endswith(('.', ';', ':')) and not re.search(r'[%;₽]|(?:срок|обязан|рубл|дней|сумма|оплат)', s, re.I):
            return (i == 0, s)
    counts = Counter(edge(lines, i) for lines in pages for i in range(len(lines)))
    blocks = []
    removed = 0
    headers = set()
    for n, lines in enumerate(pages, 1):
        for i, (s, loc) in enumerate(lines):
            key = edge(lines, i)
            if (key and counts[key] >= max(2, len(pages)*.6)) or (
                    i in (0,len(lines)-1) and not loc and PAGENO.fullmatch(s)
                    and (not s.isdigit() or int(s) == n) and len(lines)>1):
                if key and not PAGENO.fullmatch(s):
                    headers.add(s)
                removed += 1
                continue
            prev = blocks[-1] if blocks else None
            continuation=(not loc and prev and not prev[2]) or (
                loc=='OCR' and prev and prev[2]=='OCR' and prev[3]==n and s[0].islower())
            if (continuation and NUMBER.match(prev[0]) and not NUMBER.match(s)
                    and not SECTION.match(s) and not s.isupper() and not prev[0].endswith(('.', '!', '?', ';', ':'))
                    and len(prev[0])+len(s) < 3900 and prev[3] >= n-1):
                prev[0] += ' ' + s
                prev[3] = n
            else:
                blocks.append([s, n, loc, n])
    if removed:
        warnings.append(f'Исключены повторяющиеся колонтитулы и номера страниц ({removed}). Проверьте границы пунктов.' + (' Исключённый текст — ' + ' / '.join(sorted(headers)) if headers else ''))
    return blocks
