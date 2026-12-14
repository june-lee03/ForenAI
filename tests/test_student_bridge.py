import hashlib
import io
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from classroom_fixture import make_case
from service.classroom import publish, student_package, close_assignment, submit_with_review
from service.student_bridge import launch_info, installer_package, INSTALLER_FILES


class StudentBridgeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = make_case(temp.name)
        self.db = Path(temp.name) / 'test.sqlite3'
        self.token = publish(self.root, self.db)
        self.package = student_package(self.token, self.db)

    def test_url_is_only_evidence_digest(self):
        with zipfile.ZipFile(io.BytesIO(self.package)) as z:
            sha = hashlib.sha256(z.read('evidence.raw')).hexdigest()
        self.assertEqual(launch_info(self.package), (f'ForenAI_{sha[:16]}.zip', f'forenai-autopsy://open/{sha}'))
        self.assertNotIn(self.token, launch_info(self.package)[1])

    def test_repeat_same_package_same_link(self):
        self.assertEqual(launch_info(self.package), launch_info(self.package))

    def test_extra_entries_rejected(self):
        b = io.BytesIO(self.package)
        with zipfile.ZipFile(b, 'a') as z:
            z.writestr('teacher/answers.json', '{}')
        with self.assertRaises(ValueError):
            launch_info(b.getvalue())

    def test_missing_raw_rejected(self):
        b = io.BytesIO()
        with zipfile.ZipFile(b, 'w') as z:
            z.writestr('student/questions.json', '{}')
        with self.assertRaises(ValueError):
            launch_info(b.getvalue())

    def test_empty_raw_rejected(self):
        b = io.BytesIO()
        with zipfile.ZipFile(b, 'w') as z:
            z.writestr('student/questions.json', '{}')
            z.writestr('evidence.raw', b'')
        with self.assertRaises(ValueError):
            launch_info(b.getvalue())

    def test_installer_contains_only_expected_scripts(self):
        with zipfile.ZipFile(io.BytesIO(installer_package())) as z:
            self.assertEqual(set(z.namelist()), set(INSTALLER_FILES))
            self.assertIsNone(z.testzip())
            self.assertNotIn(b'http://', z.read('Launch_ForenAI.ps1'))
            self.assertNotIn(b'https://', z.read('Launch_ForenAI.ps1'))

    def test_closed_assignment_cannot_download(self):
        close_assignment(self.token, self.db)
        self.assertIsNone(student_package(self.token, self.db))

    def test_bridge_keeps_original_submission(self):
        launch_info(self.package)
        review = submit_with_review(self.token, '1000', 'Student', [
            dict(question_id='Q1', submitted_value='sample.txt', evidence_type='file', evidence_reference='lab/sample.txt'),
            dict(question_id='Q2', submitted_value='lab/sample.txt', evidence_type='file', evidence_reference='lab/sample.txt'),
        ], self.db)
        self.assertEqual(review['total_score'], 100)
        self.assertTrue(review['items'][0]['solution_steps'])
