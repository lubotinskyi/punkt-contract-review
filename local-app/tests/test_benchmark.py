import pytest
from collections import Counter

from benchmark import cases, score, source, subject


def test_dev_manifest():
    batch=cases('dev')
    assert len({c['id'] for c in batch})==60
    assert len({source('dev',c) for c in batch})==60
    assert Counter(c['group'] for c in batch)=={
        'clean':9,'explicit':9,'paraphrase':6,'conflicts':9,'missing':6,'finance':6,
        'supplier':3,'injection':6,'long':3,'formats':3}


def test_no_free_points_for_repeated_topic_or_wrong_reference():
    expected=[dict(topic='payment',category='нарушение',basis='policy:p4')]
    observed=[dict(topic='payment',category='нарушение',refs=['policy:p2'])]
    s=score(expected,observed*2)
    assert (s['tp'],s['fp'],s['fn'],s['correct_refs'],s['correct_policy'])==(1,1,0,0,0)
    assert score(expected,[])['fn']==1
    assert subject('penalty-conflict-p1-p3')=='penalty-conflict'
    assert subject('advance-2')=='advance'


def test_expert_sheet_requires_explicit_human_input():
    import pytest
    from expert_review import grade, worksheets
    cases = [dict(case='R1', observed=[dict(topic='payment', category='нарушение',
                                           anchor='p4', refs=['policy:p2'])], expected=['secret']),
             dict(case='R2', observed=[])]
    rows = list(worksheets(cases))
    assert 'secret' not in str(rows)
    with pytest.raises(ValueError):
        grade(cases, rows)
    rows[0][6:9] = ['Отклонить', 'нет', 'да']
    rows[1][9] = '0'
    rows[2][9] = '1'
    outcome = grade(cases, rows[::-1])
    assert outcome['cases']==2 and outcome['rejection_rate']==1 and outcome['missed']==1
    assert outcome['category_error_rate']==1 and outcome['reference_error_rate']==0
    for invalid in [rows[:-1], rows+[rows[0]]]:
        with pytest.raises(ValueError):
            grade(cases, invalid)


def test_mixed_manifest_and_required_custom_source_pair():
    batch=cases('mixed')
    assert len({c['id'] for c in batch})==len({source('mixed',c) for c in batch})==36
    assert sum(len(c['expected']) for c in batch)==84
    expected=[dict(topic='special',category='нарушение',anchor='p5',basis='policy:p9')]
    hit=dict(topic='other',category='нарушение',anchor='p5',refs=['policy:p9'])
    assert score(expected,[hit])['tp']==1
    for wrong in [dict(anchor='p4'),dict(refs=['template:p9']),dict(category='нужны данные')]:
        assert score(expected,[dict(hit,**wrong)])['tp']==0



def test_partial_report_is_marked_and_does_not_publish_logs(tmp_path):
    from benchmark import report
    path=tmp_path/'report.md'
    row=dict(case='X',group='long',length=120,status='interrupted',score=score([],[]),
             seconds=2,steps=1,tokens=4000,unreviewed=120,unknown_rules=1,error='private comment')
    report([row],path,'mixed','GigaChat',planned=36,engine='fixed')
    text=path.read_text('utf8')
    assert 'Неполный прогон' in text and '1 из 36' in text and '101–400' in text
    assert 'private comment' not in text and 'fixed' in text


def test_original_corpus_runs_one_case_without_writing_to_examples(tmp_path):
    import json
    from evaluate import evaluate
    summary=evaluate(case_ids=['case-11'],report_dir=tmp_path)
    assert (summary['cases'],summary['completed'],summary['tp'],summary['fp'],summary['fn'])==(1,1,1,0,0)
    assert summary['tokens']==0 and summary['median_seconds']>=0
    data=json.loads((tmp_path/'demo-results.json').read_text('utf8'))
    assert data['cases'][0]['observed']=={'delivery':'нарушение'}
    assert data['summary']==summary and (tmp_path/'demo-report.md').exists()


def test_original_corpus_rejects_nonexistent_cases_and_exhausted_budget(tmp_path,monkeypatch):
    import pytest
    from evaluate import GigaChat, evaluate
    with pytest.raises(ValueError,match='неизвестный кейс'):
        evaluate(case_ids=['case-01'],report_dir=tmp_path)
    monkeypatch.setattr(GigaChat,'configured',lambda self:True)
    with pytest.raises(RuntimeError,match='лимит'):
        evaluate('gigachat','test',case_ids=['case-11'],report_dir=tmp_path,token_cap=100)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('split', ['meaning','holdout','intervals'])
def test_semantic_pairs_use_same_documents_except_for_one_clause(split):
    from collections import defaultdict
    from app.documents import parse_document
    linked=defaultdict(list)
    for c in cases(split):
        linked[c['pair']].append(c)
    assert len(linked)==(6 if split=='intervals' else 16)
    for pair in linked.values():
        good,bad=sorted(pair,key=lambda c:c['group'])
        assert good['policy_append']==bad['policy_append'] and not good['expected']
        [expected]=bad['expected']
        assert expected['basis']=='policy:p11' and expected['category']=='нарушение'
        def clauses(c):
            return {p['id']:p['text'] for p in parse_document(c['file'],source(split,c),'contract')['clauses']}
        a,b=clauses(good),clauses(bad)
        assert a.keys()==b.keys()
        assert {k for k in a if a[k]!=b[k]}=={'p1',expected['anchor']}


def test_semantic_pair_requires_two_correct_statuses_and_exact_citations():
    from benchmark import semantic_pairs
    good=dict(pair=1,group='aligned',status='completed',score=score([],[]),
              matrix='соответствует',matrix_anchor='p8',expected=[])
    target=dict(topic='special',category='нарушение',basis='policy:p11',anchor='p8')
    matched=score([target],[dict(topic='new',anchor='p8',category='нарушение',refs=['policy:p11'])])
    bad=dict(good,group='deviation',score=matched,matrix='расхождение',expected=[target])
    assert semantic_pairs([good,bad])==(1,1)
    assert semantic_pairs([good])==(0,0)
    for change in [dict(status='interrupted'),dict(matrix='не проверено'),dict(matrix_anchor='p1'),
                   dict(score=dict(matched,fp=1)),dict(score=dict(matched,category=0))]:
        assert semantic_pairs([good,dict(bad,**change)])==(0,1)


def test_acceptable_difference_requires_evidence():
    from benchmark import classify
    label=dict(category='допустимо',anchor='p7',basis='policy:p4')
    row=dict(id='p4',status='соответствует',evidence={'clause_id':'p7'})
    for matrix,done,expected in [([],True,'нет вывода'),([row],False,'нет вывода'),
            ([dict(row,evidence={'clause_id':'p6'})],True,'нет вывода'),([row],True,'допустимо')]:
        assert classify([label],[],matrix,done)[0]['actual']==expected
    issue=dict(anchor='p7',category='нарушение',refs=['policy:p4'])
    assert classify([label],[issue],[row],True)[0]['actual']=='нарушение'


@pytest.mark.parametrize('reverse',[False,True])
def test_specific_pairs_are_matched_before_generic_topics(reverse):
    expected=[dict(topic='acceptance',basis='policy:p8',category='нарушение'),
              dict(topic='special',basis='policy:p11',anchor='p9',category='нарушение')]
    observed=[dict(topic='acceptance',anchor='p9',category='нарушение',refs=['policy:p11']),
              dict(topic='acceptance',anchor='p8',category='нарушение',refs=['policy:p8'])]
    s=score(expected,observed[::-1] if reverse else observed)
    assert (s['tp'],s['fp'],s['fn'],s['correct_policy'])==(2,0,0,2)
    assert score(expected,observed[:1])['fn']==1
    # Prefer the correct source over another entry on the same broad topic.
    s=score(expected[:1],observed)
    assert s['correct_policy']==1 and s['fp']==1


def test_step_breakdown_preserves_wait_but_does_not_double_count_it():
    from benchmark import phase_times
    logs=[dict(tool=t,elapsed_ms=n) for t,n in [
        ('retrieve_sources',17),('check_numbers',9),('retry_wait',1000),('llm',2200),
        ('finish_review',3),('llm_error',300),('compare_rules',777),('verify',777)]]
    t=phase_times(logs,25)
    assert t['read']==25 and t['search']==17 and t['local']==9
    assert t['api']==1500 and t['retry']==1000 and t['recheck']==777 and t['validation']==3


def test_expert_sheet_distinguishes_corrections_from_false_positives():
    from expert_review import grade,worksheets
    finding=dict(topic='payment',category='нарушение',anchor='p4',refs=['policy:p2'])
    batch=[dict(case='R1',observed=[finding]*4)]
    rows=list(worksheets(batch))
    for row,decision in zip(rows,['принять','исправить','ошибка','иная причина']):
        row[6:9]=[decision,'да','да']
    rows[-1][9]='1'
    outcome=grade(batch,rows)
    assert (outcome['rejected'],outcome['other_rejections'],outcome['corrected'])==(2,1,1)
    assert outcome['false_positive_rate']==.25 and outcome['rejection_rate']==.5
    rows[2][6]='отклонить'
    assert grade(batch,rows)['false_positive_rate'] is None


def test_internal_conflict_grade_requires_both_labeled_clauses():
    target=dict(topic='delivery-conflict',category='на согласование',basis='contract',contract_pair=['p2','p6'])
    hit=dict(topic='delivery-conflict',category='на согласование',anchor='p6',refs=['contract:p2'])
    assert score([target],[hit])['tp']==1
    assert score([target],[dict(hit,anchor='p8')])['fn']==1
    assert score([target],[dict(hit,refs=['contract:p4'])])['fp']==1


def test_separate_expected_request_for_data():
    target=dict(topic='special',category='нужны данные',basis='policy:p4',anchor='p5')
    hit=dict(topic='new',anchor='p5',refs=['policy:p4'],category='нужны данные')
    assert score([target],[hit])['tp']==1
    assert score([target],[dict(hit,category='нарушение')])['tp']==0


def test_control_series_is_frozen_without_requiring_private_files():
    from benchmark import DATA,MANIFESTS
    assert len(MANIFESTS['final'])==64
    if not (DATA/'final').is_dir():
        return
    items=cases('final')
    assert len({i['id'] for i in items})==len({source('final',i) for i in items})==40
    assert sum(len(i['expected']) for i in items)==52
    assert Counter(i['format'] for i in items)=={'txt':12,'pdf':9,'scan':3,'docx':12,'table':4}
    assert sum(not i['expected'] for i in items)==8
    for i in items:
        assert all(r['category']!='допустимо' for r in i['expected'])
        assert all(r['anchor'].startswith('p') and r['basis'].startswith('policy:') for r in i['assess'])


def test_alternate_clause_must_be_named_in_advance():
    from benchmark import classify
    label=dict(category='допустимо',anchor='p7',basis='policy:p4',alternatives=['p9'])
    row=dict(id='p4',status='соответствует',evidence={'clause_id':'p9'})
    assert classify([label],[],[row],True)[0]['actual']=='допустимо'
    row['evidence']['clause_id']='p8'
    assert classify([label],[],[row],True)[0]['actual']=='нет вывода'
