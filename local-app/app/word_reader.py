import io
import re
import zipfile
from collections import defaultdict

from docx import Document
from docx.oxml.ns import qn
from lxml.etree import XMLSyntaxError


def read_word(data, warnings):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist()) > 24*1024*1024:
                raise ValueError('Слишком большой распакованный DOCX')
        doc = Document(io.BytesIO(data))
    except (zipfile.BadZipFile, XMLSyntaxError, KeyError) as exc:
        raise ValueError('Не удалось прочитать DOCX. Проверьте формат и защиту документа.') from exc

    counters = defaultdict(dict)
    def prefix(p):
        props = p._p.find(qn('w:pPr') + '/' + qn('w:numPr'))
        style = p.style
        seen = set()
        while props is None and style is not None and style.style_id not in seen:
            seen.add(style.style_id)
            props = style.element.find(qn('w:pPr') + '/' + qn('w:numPr'))
            style = style.base_style
        if props is None or props.numId is None or not props.numId.val:
            return ''
        try:
            num = props.numId.val
            level = props.ilvl.val if props.ilvl is not None else 0
            root = doc.part.numbering_part.element
            instance = root.num_having_numId(num)
            abstract = instance.abstractNumId.val
            definition = root.xpath(f'w:abstractNum[@w:abstractNumId="{abstract}"]/w:lvl[@w:ilvl="{level}"]')[0]
            fmt = definition.find(qn('w:numFmt')).get(qn('w:val'))
            if fmt == 'bullet':
                return '• '
            if fmt != 'decimal':
                raise ValueError()
            pattern = definition.find(qn('w:lvlText')).get(qn('w:val'))
            start = instance.xpath(f'w:lvlOverride[@w:ilvl="{level}"]/w:startOverride/@w:val') or [definition.find(qn('w:start')).get(qn('w:val'))]
            values = counters[num]
            for k in list(values):
                if k > level:
                    del values[k]
            values[level] = values.get(level, int(start[0]) - 1) + 1
            return re.sub(r'%([1-9])', lambda m:str(values[int(m[1])-1]), pattern) + ' '
        except (IndexError, TypeError, ValueError, KeyError, AttributeError, NotImplementedError):
            message = 'Сложная нумерация Word. Сверьте номера пунктов с оригиналом.'
            if message not in warnings:
                warnings.append(message)
            return ''

    rows = []
    table = 0
    for pos, part in enumerate(doc.iter_inner_content(), 1):
        if hasattr(part,'rows'):
            table += 1
            for index, row in enumerate(part.rows,1):
                cells = [c.text.strip() for c in {id(c._tc):c for c in row.cells}.values()]
                if any(cells):
                    rows.append((' | '.join(cells), None, f'табл. {table}, строка {index}', None))
        elif part.text.strip():
            label = prefix(part)
            for i, line in enumerate(re.split(r'\n(?=\s*\d+(?:\.\d+)*[.)]\s)',part.text.strip())):
                rows.append(((label if i == 0 else '') + line.strip(),None,f'блок {pos}',None))
    if doc.inline_shapes:
        warnings.append('В DOCX есть изображения. Для проверки текста на них сохраните страницы как PDF со сканами.')
    if doc.element.body.xpath('.//w:ins|.//w:del|.//w:txbxContent'):
        warnings.append('В документе есть правки или текстовые поля. Сверьте текст с итоговой версией Word.')
    return rows
