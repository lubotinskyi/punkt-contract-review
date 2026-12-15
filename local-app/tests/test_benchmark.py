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
