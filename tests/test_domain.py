from unittest import TestCase

from app.domain.contracts import POLICY,Q,RECORDS
from app.domain.engine import evaluate
from app.domain.workflow import apply


C = {'actor':'demo-viewer','role':'viewer','revision':1,'generation':1}
CHANGE = {'permit':'CP-TEAM','revision':4,'notice':'PN-56','hours':[[655,710]]}


def merge(records,operation):
    index = {row['id']:row for row in records}
    index.update((row['id'],row) for row in operation['changes'])
    return list(index.values())


class PermitTests(TestCase):
    def test_dialogue_reuses_saved_landing_group_and_craft(self):
        answer = evaluate(Q,RECORDS,POLICY,C)
        self.assertEqual(answer['context']['zone'],'south-gate')
        self.assertEqual(answer['items'][0]['citation']['clause'],'清水团发-4.1')

    def test_replacement_invalidates_old_group_citation_and_uses_public_desk(self):
        rows = merge(RECORDS,apply('replace_permit',CHANGE,RECORDS,POLICY,C))
        answer = evaluate(Q,rows,POLICY,C)
        self.assertEqual(answer['items'][0]['id'],'CP-PUBLIC')
        self.assertEqual(answer['stale_citations'],['CP-TEAM'])

    def test_no_group_access_from_user_provided_name_alone(self):
        direct = {'text':'闸南','group':'trail-team','craft':3,'minute':590,'day':18}
        answer = evaluate(direct,RECORDS,POLICY,dict(C,actor='guest'))
        self.assertEqual([row['id'] for row in answer['items']],['CP-PUBLIC'])

    def test_another_actor_cannot_inherit_thread_or_see_stale_citation(self):
        answer = evaluate(Q,RECORDS,POLICY,dict(C,actor='guest'))
        self.assertEqual(answer['missing'],['zone','craft'])
        self.assertNotIn('group',answer['context'])

    def test_ambiguous_landing_question_removes_previous_zone(self):
        asked = evaluate(dict(Q,text='闸南还是湾口'),RECORDS,POLICY,C)
        self.assertIn('zone',asked['missing'])

    def test_capture_sets_version_and_rejects_concurrent_turn(self):
        operation = {'thread':'THREAD-11','revision':2,'query':{'day':18,'minute':590}}
        update = apply('capture_turn',operation,RECORDS,POLICY,C)
        self.assertEqual(update['response']['citations']['CP-TEAM'],4)
        with self.assertRaisesRegex(ValueError,'回合改版'):
            apply('capture_turn',operation,merge(RECORDS,update),POLICY,C)

    def test_invalid_overlapping_hours_refuse_publication(self):
        with self.assertRaisesRegex(ValueError,'交叠'):
            apply('replace_permit',dict(CHANGE,hours=[[510,545],[540,600]]),RECORDS,POLICY,C)

    def test_half_open_time_and_boolean_craft_count(self):
        self.assertEqual(evaluate(dict(Q,minute=710),RECORDS,POLICY,C)['items'],[])
        with self.assertRaises(ValueError):
            evaluate(dict(Q,craft=True),RECORDS,POLICY,C)
