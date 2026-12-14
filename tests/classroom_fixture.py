"""Synthetic package for classroom tests only (not a real forensic image)."""
import hashlib
import json
import zipfile
from pathlib import Path


def make_case(parent):
    p = Path(parent) / "fixtures" / "case_classroom_test"
    (p / "student").mkdir(parents=True, exist_ok=True)
    (p / "teacher").mkdir(exist_ok=True)
    q = dict(case_id=p.name, case_title="Synthetic case", description="Unit test", objective="Test", difficulty="easy", questions=[dict(id="Q1", question="File name?"), dict(id="Q2", question="File path?")])
    answers = [dict(question_id="Q1", answer_type="filename", expected_value="sample.txt", evidence_type="file", evidence_reference="lab/sample.txt"), dict(question_id="Q2", answer_type="filepath", expected_value="lab/sample.txt", evidence_type="file", evidence_reference="lab/sample.txt")]
    for item in answers:
        item.update(solution_steps=["Inspect file", "Check name"], explanation="Synthetic explanation", learning_point="File evidence", limitations="Unit test only")
    raw = b"synthetic classroom fixture, not a disk image"
    def write(path, value):
        path.write_text(json.dumps(value), encoding="utf-8")
    write(p / "student/questions.json", q)
    write(p / "teacher/answers.json", dict(case_id=p.name, answers=answers))
    write(p / "execution_result.json", dict(case_id=p.name, status="success", sha256=hashlib.sha256(raw).hexdigest()))
    with zipfile.ZipFile(p / "student_case.zip", "w") as z:
        z.writestr("evidence.raw", raw)
        z.writestr("student/questions.json", json.dumps(q))
    return p
