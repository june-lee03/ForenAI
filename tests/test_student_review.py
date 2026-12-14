import io, json, tempfile, unittest, zipfile
from pathlib import Path
from service.classroom import (publish, public_questions, student_package, submit_with_review, autopsy_package, scores, close_assignment)
from classroom_fixture import make_case
class StudentReviewTest(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.db=Path(t.name)/'db.sqlite3'
        self.sample=make_case(self.db.parent)
        self.token=publish(self.sample,self.db)
        self.key=json.loads((self.sample/'teacher/answers.json').read_text(encoding='utf-8'))
        self.items=[dict(question_id=a['question_id'],submitted_value=a['expected_value'],evidence_type=a['evidence_type'],evidence_reference=a['evidence_reference']) for a in self.key['answers']]
    def test_review_after_success(self):
        r=submit_with_review(self.token,'1','Student',self.items,self.db)
        self.assertEqual(r['total_score'],100)
        self.assertEqual(scores(self.token,self.db)[0]['score'],100)
        for g,a in zip(r['items'],self.key['answers']):
            self.assertEqual(g['expected_value'],a['expected_value']); self.assertEqual(g['solution_steps'],a['solution_steps'])
    def test_wrong_answer(self):
        items=[dict(x,submitted_value='wrong',evidence_reference='') for x in self.items]
        r=submit_with_review(self.token,'2','Student',items,self.db)
        self.assertEqual(r['total_score'],0); self.assertTrue(all(not x['value_correct'] for x in r['items']))
    def test_duplicate_and_closed(self):
        submit_with_review(self.token,'1','Student',self.items,self.db)
        with self.assertRaises(ValueError): submit_with_review(self.token,'1','Other',self.items,self.db)
        close_assignment(self.token,self.db)
        with self.assertRaises(ValueError): submit_with_review(self.token,'2','Student',self.items,self.db)
    def test_bundle_no_answers(self):
        p=student_package(self.token,self.db)
        with zipfile.ZipFile(io.BytesIO(autopsy_package(p))) as z, zipfile.ZipFile(io.BytesIO(p)) as original:
            self.assertEqual(set(z.namelist()),set(original.namelist())|{'Autopsy_Start.ps1','Autopsy_Start.cmd','Autopsy_README.txt'})
            self.assertEqual(z.getinfo('evidence.raw').CRC,original.getinfo('evidence.raw').CRC)
            self.assertEqual(json.loads(z.read('student/questions.json')),public_questions(self.token,self.db))
            self.assertIsNone(z.testzip())
    def test_reject_extra_files(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z: z.writestr('teacher/answers.json','{}')
        with self.assertRaises(ValueError): autopsy_package(b.getvalue())
