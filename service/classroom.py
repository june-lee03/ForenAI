"""ForenAI classroom prototype: isolated student portal and persistent grades."""
from pathlib import Path
from datetime import datetime, timezone
import sqlite3, secrets, json, re, zipfile, io, hashlib
from contextlib import contextmanager
from service.grading import grade_answer

DB = Path(__file__).resolve().parents[1] / "classroom_data" / "classroom.sqlite3"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
STUDENT_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")

def now():
    return datetime.now(timezone.utc).isoformat()

@contextmanager
def connect(db=DB):
    db = Path(db)
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript("""
        CREATE TABLE IF NOT EXISTS assignments(
            token TEXT PRIMARY KEY, title TEXT NOT NULL, questions TEXT NOT NULL,
            answers TEXT NOT NULL, package BLOB NOT NULL, created TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS submissions(
            token TEXT NOT NULL REFERENCES assignments(token),
            student_id TEXT NOT NULL, name TEXT NOT NULL, score REAL NOT NULL,
            submitted TEXT NOT NULL, result TEXT NOT NULL,
            PRIMARY KEY(token, student_id));
        """)
        with con:
            yield con
    finally:
        con.close()

def publish(case_dir, db=DB):
    """Snapshot existing real student ZIP and answer key, never expose teacher ZIP."""
    p = Path(case_dir)
    q = json.loads((p/"student/questions.json").read_text(encoding="utf-8"))
    a = json.loads((p/"teacher/answers.json").read_text(encoding="utf-8"))
    r = json.loads((p/"execution_result.json").read_text(encoding="utf-8"))
    cid = q["case_id"]
    if cid.startswith("mock_") or "mock_dev" in p.parts or r.get("status") != "success":
        raise ValueError("실제 성공 사건만 배포할 수 있습니다.")
    if cid != a["case_id"] or cid != r["case_id"] or p.name != cid:
        raise ValueError("사건 ID가 일치하지 않습니다.")
    # Construct a strict public view, excluding answer types, action IDs, etc.
    public = {k:q[k] for k in ("case_id","case_title","description","objective","difficulty")}
    if any(not isinstance(v,str) for v in public.values()):
        raise ValueError("학생 자료 형식 오류")
    public["questions"] = [{"id":x["id"],"question":x["question"]} for x in q["questions"]]
    ids = [x["id"] for x in public["questions"]]
    if not ids or len(set(ids))!=len(ids) or set(ids)!={x["question_id"] for x in a["answers"]} or len(ids)!=len(a["answers"]):
        raise ValueError("문항과 정답 ID가 일치하지 않습니다.")
    if any(not isinstance(x["question"],str) for x in public["questions"]):
        raise ValueError("문항 형식 오류")
    # Validate key with the same grader and compare the ZIP's RAW hash.
    perfect = {"case_id":cid,"answers":[dict(question_id=x["question_id"],submitted_value=x["expected_value"],evidence_type=x["evidence_type"],evidence_reference=x["evidence_reference"]) for x in a["answers"]]}
    if grade_answer(perfect,a)["total_score"] != 100:
        raise ValueError("정답지 검증 실패")
    path = p/"student_case.zip"
    if path.stat().st_size > 128*1024*1024:
        raise ValueError("학생 ZIP은 128MiB 이하만 지원합니다.")
    package = path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(package)) as arc:
        if sorted(arc.namelist()) != ["evidence.raw","student/questions.json"]:
            raise ValueError("학생 ZIP에 허용되지 않은 파일이 있습니다.")
        if arc.getinfo("evidence.raw").file_size > 512*1024*1024:
            raise ValueError("RAW 이미지가 512MiB를 초과합니다.")
        if arc.getinfo("student/questions.json").file_size > 1024*1024:
            raise ValueError("문제지 크기 제한 초과")
        if json.loads(arc.read("student/questions.json")) != public:
            raise ValueError("학생 ZIP 문제지와 현재 문제지가 다르거나 추가 필드가 있습니다.")
        h=hashlib.sha256()
        with arc.open("evidence.raw") as f:
            for chunk in iter(lambda:f.read(1024*1024),b""):
                h.update(chunk)
        if h.hexdigest().lower()!=str(r.get("sha256","")).lower():
            raise ValueError("학생 ZIP의 RAW SHA-256 불일치")
    token=secrets.token_urlsafe(32)
    with connect(db) as c:
        c.execute("INSERT INTO assignments(token,title,questions,answers,package,created) VALUES(?,?,?,?,?,?)",
                  (token,public["case_title"],json.dumps(public,ensure_ascii=False),json.dumps(a,ensure_ascii=False),package,now()))
    return token

def public_questions(token, db=DB):
    if not isinstance(token,str) or not TOKEN.fullmatch(token):
        return None
    with connect(db) as c:
        r=c.execute("SELECT questions FROM assignments WHERE token=? AND active=1",(token,)).fetchone()
    return json.loads(r["questions"]) if r else None

def student_package(token, db=DB):
    if not isinstance(token,str) or not TOKEN.fullmatch(token):
        return None
    with connect(db) as c:
        r=c.execute("SELECT package FROM assignments WHERE token=? AND active=1",(token,)).fetchone()
    return bytes(r["package"]) if r else None

def _submit(token, student_id, name, items, db=DB, *, review=False):
    if not isinstance(token,str) or not TOKEN.fullmatch(token):
        raise ValueError("유효하지 않은 링크입니다.")
    student_id=student_id.strip().upper()
    name=name.strip()
    if not STUDENT_ID.fullmatch(student_id) or not 1<=len(name)<=50 or any(ord(x)<32 for x in name):
        raise ValueError("학번(영문/숫자/하이픈/밑줄 1~32자)과 이름(1~50자)을 확인하세요.")
    with connect(db) as c:
        c.execute("BEGIN IMMEDIATE")
        r=c.execute("SELECT questions,answers FROM assignments WHERE token=? AND active=1",(token,)).fetchone()
        if not r:
            raise ValueError("마감되었거나 유효하지 않은 과제입니다.")
        if c.execute("SELECT 1 FROM submissions WHERE token=? AND student_id=?",(token,student_id)).fetchone():
            raise ValueError("이미 제출된 학번입니다. 교수자에게 문의하세요.")
        q=json.loads(r["questions"])
        a=json.loads(r["answers"])
        ids=[x["id"] for x in q["questions"]]
        if not isinstance(items,list) or len(items)!=len(ids) or [x.get("question_id") for x in items]!=ids:
            raise ValueError("문항 형식 오류")
        for item in items:
            for k in ("submitted_value","evidence_type","evidence_reference"):
                if not isinstance(item.get(k),str) or len(item[k])>2000:
                    raise ValueError("답안 입력 길이 제한 초과")
        graded=grade_answer({"case_id":q["case_id"],"answers":items},a)
        c.execute("INSERT INTO submissions VALUES(?,?,?,?,?,?)",
                  (token,student_id,name,graded["total_score"],now(),json.dumps(graded,ensure_ascii=False)))
    if not review:
        return graded["total_score"]
    # Only return this to the session that completed a new, committed submission.
    # No public lookup by student ID or assignment token is provided.
    by_id = {x["question_id"]: x for x in a["answers"]}
    questions = {x["id"]: x["question"] for x in q["questions"]}
    submitted = {x["question_id"]: x for x in items}
    return {"total_score": graded["total_score"], "items": [
        {**g, "question": questions[g["question_id"]],
         "submitted_value": submitted[g["question_id"]]["submitted_value"],
         "submitted_evidence_type": submitted[g["question_id"]]["evidence_type"],
         "submitted_evidence_reference": submitted[g["question_id"]]["evidence_reference"],
         **{k: by_id[g["question_id"]].get(k, [] if k == "solution_steps" else "")
            for k in ("expected_value", "evidence_type", "evidence_reference", "solution_steps",
                      "explanation", "learning_point", "limitations")}}
        for g in graded["items"]]}


def submit(token, student_id, name, items, db=DB):
    return _submit(token, student_id, name, items, db)


def submit_with_review(token, student_id, name, items, db=DB):
    return _submit(token, student_id, name, items, db, review=True)


def autopsy_package(package):
    """Add fixed local launcher files to the already validated student-only ZIP."""
    buf = io.BytesIO(package)
    tools = Path(__file__).resolve().parents[1] / "student_tools"
    with zipfile.ZipFile(buf, "a", compression=zipfile.ZIP_DEFLATED) as arc:
        if sorted(arc.namelist()) != ["evidence.raw", "student/questions.json"]:
            raise ValueError("학생 ZIP 형식 오류")
        for name in ("Autopsy_Start.ps1", "Autopsy_Start.cmd", "Autopsy_README.txt"):
            arc.write(tools / name, name)
    return buf.getvalue()


def assignments(db=DB):
    with connect(db) as c:
        return [dict(r) for r in c.execute("SELECT token,title,created,active FROM assignments ORDER BY created DESC")]

def scores(token, db=DB):
    with connect(db) as c:
        return [dict(r) for r in c.execute("SELECT student_id,name,score,submitted FROM submissions WHERE token=? ORDER BY submitted",(token,))]

def close_assignment(token, db=DB):
    with connect(db) as c:
        c.execute("UPDATE assignments SET active=0 WHERE token=?",(token,))

def delete_assignment(token, db=DB):
    with connect(db) as c:
        c.execute("DELETE FROM submissions WHERE token=?",(token,))
        c.execute("DELETE FROM assignments WHERE token=?",(token,))


def active_token_for_case(case_id, db=DB):
    """Find the latest still-open assignment, without requiring SQLite JSON extensions."""
    with connect(db) as c:
        for r in c.execute('SELECT token, questions FROM assignments WHERE active=1 ORDER BY created DESC'):
            if json.loads(r['questions']).get('case_id') == case_id:
                return r['token']
    return None
