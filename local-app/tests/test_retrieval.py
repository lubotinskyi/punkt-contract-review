from types import SimpleNamespace
import pytest
from app import retrieval
from app.documents import parse_document
from app.rule_checks import policy_rules


def doc(text, role='contract'):
    return parse_document('terms.txt',text.encode(),role)


def inputs():
    policy = doc('1. Срок оплаты не более 20 дней.\n2. Договор должен содержать порядок приёмки по количеству и качеству.', 'policy')
    form = doc('2. Гарантия на оборудование.\n3. Оплата после приёмки.', 'template')
    return form, policy_rules(SimpleNamespace(policy=policy))


@pytest.mark.parametrize('hybrid',[False,True])
def test_reverse_search_does_not_infer_acceptance_from_payment(hybrid):
    if hybrid and not retrieval.ENABLED:
        pytest.skip('MiniLM not installed')
    form,rules = inputs()
    contract = doc('4.2. Срок оплаты 30 дней после приёмки.')
    result = retrieval.alignment(contract,form,rules,hybrid)
    assert result['by_clause']['p1']['rules'][0]=='p1'
    assert result['by_rule']=={'p1':['p1'],'p2-quality':[],'p2-quantity':[]}
    assert set(result['by_template'])=={'p1','p2'}
    assert all(r.status=='не проверено' for r in rules.values())


def test_sources_from_current_upload_only():
    first = doc('2.1. Срок оплаты после приёмки.','policy')
    second = doc(first['text'],'policy')
    for source in (first,second):
        assert retrieval.search(source,'срок оплаты')[0]['document_id']==source['id']


def test_empty_and_unrelated():
    assert retrieval.alignment(doc('Текст'),doc('Образец','template'),{},False)['by_rule']=={}
    assert not retrieval.search(doc('!!!'),'???')
    with pytest.raises(ValueError):
        retrieval.search(doc('Текст'),' ')


@pytest.mark.skipif(not retrieval.ENABLED,reason='MiniLM not installed')
def test_embeddings_use_tail_and_reuse_index():
    prefix='условие '*180
    retrieval.vectors.cache_clear()
    texts=(prefix+'срок оплаты',prefix+'поставка товара')
    vectors=retrieval.vectors(texts)
    assert vectors.shape==(2,384)
    assert abs(vectors[0]-vectors[1]).max()>.0001
    assert retrieval.vectors(texts) is vectors
    assert retrieval.vectors(texts[::-1]) is not vectors
    assert retrieval.vectors.cache_info().hits==1
