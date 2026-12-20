"""Build the external protocol and the internal review sheet from one saved revision."""
import io
import re
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from .models import ProtocolTemplate
from .audit import coverage_summary

MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
DECISIONS = {'accepted':'Включено', 'rejected':'Отклонено', 'pending':'Без решения'}
CORRECTIONS = {'fixed':'Исправлено', 'open':'Замечание осталось', 'pending':'Не сверено'}


def paragraph(text):
    number = re.match(r'^\s*(?:(?:§|п(?:ункт)?\.?)\s*)?(\d+(?:\.\d+)*)(?:[.)]|\s+(?=\S))', text, re.I)
    return '§ '+number[1] if number else 'Фрагмент договора'


def protocol_data(task):
    """Allowlist the only fields the supplier may see. Never copy the internal analysis."""
    template = ProtocolTemplate.model_validate(task.get('protocol') or {}).model_dump()
    template['reference'] = template['reference'] or task['request']['title']
    rows = []
    for finding in task['result']['findings']:
        if finding['decision']!='accepted':
            continue
        quote = finding['contract']['quote']
        quotes=[quote]
        if task.get('protocol_format')==2:
            for ref in finding['evidence']:
                if ref['document_id']==task['request']['contract_id'] and ref['quote'] not in quotes:
                    quotes.append(ref['quote'])
        section=' и '.join(dict.fromkeys(paragraph(q) for q in quotes))
        rows.append(dict(title=finding['title'], section=section, original='\n'.join(quotes),
                         proposed=finding['suggestion'].strip() or 'Требуется согласовать редакцию.'))
    return dict(**template, revision=task['revision'], rows=rows)


def clean(value):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '', str(value))


def word_document(title, footer):
    doc=Document()
    section=doc.sections[0]
    section.page_width=Inches(8.5)
    section.page_height=Inches(11)
    section.left_margin=section.right_margin=section.top_margin=section.bottom_margin=Inches(1)
    for name,size in [('Normal',12),('Title',18),('Heading 1',15),('Heading 2',13),('Footer',10)]:
        style=doc.styles[name]
        fmt=style.paragraph_format
        fmt.line_spacing=1.1
        fmt.space_before=Pt(10 if name.startswith('Heading') else 0)
        fmt.space_after=Pt(6)
        fmt.widow_control=True
        style.font.name='Times New Roman'
        style.font.size=Pt(size)
        style.font.bold=name not in ('Normal','Footer')
        style.font.italic=False
        style.font.color.rgb=RGBColor(0,0,0)
        props=style._element.get_or_add_rPr()
        for attr in list(props.rFonts.attrib):
            if 'theme' in attr.lower():
                del props.rFonts.attrib[attr]
        for tag in ('spacing','kern'):
            for elem in props.findall(qn('w:'+tag)):
                props.remove(elem)
        for border in style._element.get_or_add_pPr().findall(qn('w:pBdr')):
            border.getparent().remove(border)
    doc.core_properties.title=clean(title)
    doc.core_properties.author='Пункт'
    p=section.footer.paragraphs[0]
    p.alignment=2
    p.add_run(clean(footer)+'   ·   ')
    field=OxmlElement('w:fldSimple')
    field.set(qn('w:instr'),'PAGE')
    p._p.append(field)
    doc.add_heading(clean(title),0)
    return doc


def finish(doc):
    output=io.BytesIO()
    doc.save(output)
    return output.getvalue()


def labeled(doc, name, text, *, keep=False):
    p=doc.add_paragraph()
    p.add_run(name+'   ').bold=True
    p.add_run(clean(text))
    p.paragraph_format.keep_with_next=keep
    return p


def protocol_word(task):
    data=protocol_data(task)
    doc=word_document(data['heading'],f"Протокол   ·   Версия {task['revision']}")
    doc.add_paragraph(clean(data['reference'])).paragraph_format.keep_with_next=True
    if data['introduction']:
        doc.add_paragraph(clean(data['introduction']))
    if not data['rows']:
        doc.add_paragraph('Согласованных замечаний для включения в протокол нет.')
    for i, row in enumerate(data['rows'],1):
        doc.add_heading(clean(f"{i}. {row['title']}"),1)
        labeled(doc,row['section']+' в проекте',row['original'],keep=len(row['original'])<700)
        labeled(doc,'Предложение',row['proposed'])
    if data['signatures']:
        p=doc.add_paragraph('Покупатель ___________________         Поставщик ___________________')
        p.paragraph_format.space_before=Pt(18)
        p.paragraph_format.keep_together=True
    return finish(doc)


def review_sheet(task, store):
    doc=word_document('Лист замечаний',f"Для внутренней проверки   ·   Версия {task['revision']}")
    cache={}
    def label(ref):
        key=ref['document_id']
        if key not in cache:
            cache[key]=store.document(key)
        document=cache[key]
        clause=next(p for p in document['clauses'] if p['id']==ref['clause_id'])
        number=paragraph(clause['text'])
        if number=='Фрагмент договора':
            number='фрагмент '+clause['id'].removeprefix('p')
        page=str(clause.get('page') or '')
        if clause.get('page_end'):
            page+='–'+str(clause['page_end'])
        return ' · '.join(filter(None,[document['name'],number,'стр. '+page if page else '',clause.get('location')]))

    result=task['result']
    findings=result['findings']
    request=task['request']
    accepted=sum(f['decision']=='accepted' for f in findings)
    doc.add_paragraph(clean(request['title']))
    mode='Правила' if request['mode']=='demo' else request.get('model') or 'Онлайн'
    doc.add_paragraph(clean(f"{mode}  ·  Замечаний {len(findings)}  ·  Принято {accepted}  ·  Отклонено {len(findings)-accepted}"))
    doc.add_paragraph(clean(result['summary']))
    if task['lawyer_note']:
        labeled(doc,'Комментарий юриста',task['lawyer_note'])
    for i,f in enumerate(findings,1):
        doc.add_heading(clean(f"{i}. {f['title']}"),1)
        labeled(doc,DECISIONS[f['decision']],f['category'],keep=True)
        for source in [f['contract'], *f['evidence']]:
            labeled(doc,label(source),source['quote'])
        doc.add_paragraph(clean(f['explanation']))
        if f['suggestion']:
            labeled(doc,'Предложение',f['suggestion'])
    if task.get('baseline'):
        doc.add_heading('Исправления поставщика',1)
        previous=task['baseline']
        doc.add_paragraph(clean(f"{previous['name']}  ·  Версия {previous['revision']}"))
        for item in previous['items']:
            labeled(doc,CORRECTIONS[task['corrections'][item['id']]],item['title'])
    if result.get('rule_checks'):
        doc.add_heading('Сверка с положениями',1)
        for rule in result['rule_checks']:
            labeled(doc,rule['status'].capitalize(),rule['requirement'],keep=True)
            refs=[label(rule['basis'])]
            if rule.get('evidence'):
                refs.append(label(rule['evidence']))
            origin=doc.add_paragraph(clean('  /  '.join(refs)))
            origin.runs[0].font.size=Pt(10)
            origin.paragraph_format.keep_with_next=bool(rule['explanation'])
            if rule['explanation']:
                doc.add_paragraph(clean(rule['explanation']))
    doc.add_heading('Границы проверки',1)
    if task.get('coverage'):
        local=sum(r.get('local',False) for r in task['coverage'].values())
        total=len(task['coverage'])
        doc.add_paragraph(f'Локально распознаны условия в {local} из {total} фрагментов.')
        if request['mode']=='gigachat':
            reviewed=len(set(result['reviewed_clause_ids']))
            doc.add_paragraph(f'Модель отметила изученными {reviewed} из {total} фрагментов.')
        state=coverage_summary(task)
        if state['pending']:
            names=[label({'document_id':request['contract_id'],'clause_id':key}) for key in state['pending']]
            labeled(doc,'Требуют ручной сверки',', '.join(names))
        for key,note in task.get('gap_notes',{}).items():
            labeled(doc,'Повторная сверка · '+label({'document_id':request['contract_id'],'clause_id':key}),note)
        for key,note in task.get('manual_checks',{}).items():
            labeled(doc,'Сверено юристом · '+label({'document_id':request['contract_id'],'clause_id':key}),note)
    ids=[request.get(k) for k in ('contract_id','template_id','policy_id','supplier_id','specification_id')]
    for key in ids+request.get('additional_policy_ids',[]):
        if key:
            item=cache.get(key) or store.document(key)
            for warning in item.get('warnings',[]):
                labeled(doc,item['name'],warning)
    for warning in result['limitations']:
        doc.add_paragraph(clean(warning))
    doc.add_paragraph('Утверждено '+task['approval']['at'][:16].replace('T',' ')+' UTC.')
    return finish(doc)
