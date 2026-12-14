import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from service.classroom import (publish, public_questions, student_package, submit,
                               assignments, scores, close_assignment, delete_assignment)

from classroom_fixture import make_case

class ClassroomTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/"test.sqlite3"
        self.sample=make_case(self.db.parent)
        self.token=publish(self.sample,self.db)
        self.key=json.loads((self.sample/"teacher/answers.json").read_text(encoding="utf-8"))
        self.items=[dict(question_id=a["question_id"],submitted_value=a["expected_value"],
                         evidence_type=a["evidence_type"],evidence_reference=a["evidence_reference"])
                    for a in self.key["answers"]]

    def test_public_data_only(self):
        q=public_questions(self.token,self.db)
        self.assertEqual(set(q),{"case_id","case_title","description","objective","difficulty","questions"})
        self.assertTrue(all(set(x)=={"id","question"} for x in q["questions"]))
        with zipfile.ZipFile(io.BytesIO(student_package(self.token,self.db))) as f:
            self.assertEqual(set(f.namelist()),{"evidence.raw","student/questions.json"})
            self.assertEqual(json.loads(f.read("student/questions.json")),q)

    def test_scores_persist_for_multiple_students(self):
        self.assertEqual(submit(self.token,"20260001","학생A",self.items,self.db),100)
        wrong=[dict(x,submitted_value="wrong",evidence_type="",evidence_reference="") for x in self.items]
        self.assertEqual(submit(self.token,"20260002","학생B",wrong,self.db),0)
        value=[dict(x,evidence_type="",evidence_reference="") for x in self.items]
        self.assertEqual(submit(self.token,"20260003","학생C",value,self.db),70)
        self.assertEqual([(x["student_id"],x["name"],x["score"]) for x in scores(self.token,self.db)],
                         [("20260001","학생A",100),("20260002","학생B",0),("20260003","학생C",70)])

    def test_evidence_only(self):
        items=[dict(x,submitted_value="") for x in self.items]
        self.assertEqual(submit(self.token,"1","학생",items,self.db),30)

    def test_duplicate(self):
        submit(self.token,"abc","학생",self.items,self.db)
        with self.assertRaises(ValueError):
            submit(self.token,"ABC","다른 학생",self.items,self.db)
        self.assertEqual(len(scores(self.token,self.db)),1)

    def test_concurrent_duplicate(self):
        def worker(_):
            try:
                submit(self.token,"1","학생",self.items,self.db)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as ex:
            self.assertEqual(sum(ex.map(worker,range(2))),1)

    def test_bad_link_and_inputs(self):
        self.assertIsNone(public_questions("../teacher/answers.json",self.db))
        self.assertIsNone(student_package("x"*43,self.db))
        with self.assertRaises(ValueError):
            submit(self.token,"","학생",self.items,self.db)
        with self.assertRaises(ValueError):
            submit(self.token,"1","",self.items,self.db)
        with self.assertRaises(ValueError):
            submit(self.token,"1","학생",self.items[:-1],self.db)
        self.assertEqual(scores(self.token,self.db),[])

    def test_assignment_isolation(self):
        other=publish(self.sample,self.db)
        self.assertNotEqual(other,self.token)
        submit(self.token,"1","학생",self.items,self.db)
        self.assertEqual(scores(other,self.db),[])
        self.assertEqual(submit(other,"1","학생",self.items,self.db),100)

    def test_close_delete(self):
        submit(self.token,"1","학생",self.items,self.db)
        close_assignment(self.token,self.db)
        self.assertIsNone(public_questions(self.token,self.db))
        self.assertIsNone(student_package(self.token,self.db))
        with self.assertRaises(ValueError):
            submit(self.token,"2","학생",self.items,self.db)
        self.assertEqual(len(scores(self.token,self.db)),1)
        delete_assignment(self.token,self.db)
        self.assertEqual(scores(self.token,self.db),[])
        self.assertEqual(assignments(self.db),[])

    def test_reject_mock(self):
        p=Path(self.tmp.name)/"mock_dev"/self.sample.name
        import shutil
        shutil.copytree(self.sample,p)
        with self.assertRaises(ValueError):
            publish(p,self.db)

    def test_reject_teacher_zip_leak(self):
        p=Path(self.tmp.name)/self.sample.name
        import shutil
        shutil.copytree(self.sample,p)
        with zipfile.ZipFile(p/"student_case.zip","a") as f:
            f.writestr("teacher/answers.json","{}")
        with self.assertRaises(ValueError):
            publish(p,self.db)

    def test_reject_modified_raw(self):
        p=Path(self.tmp.name)/self.sample.name
        import shutil
        shutil.copytree(self.sample,p)
        with zipfile.ZipFile(p/"student_case.zip","w") as f:
            f.write(p/"student/questions.json","student/questions.json")
            f.writestr("evidence.raw",b"modified")
        with self.assertRaises(ValueError):
            publish(p,self.db)
