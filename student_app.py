"""Student-only portal. Run separately from app.py."""
import streamlit as st
from service.classroom import public_questions, student_package, submit_with_review, autopsy_package
from service.student_bridge import launch_info, installer_package
import hashlib
import streamlit.components.v1 as components

st.set_page_config(page_title="ForenAI 학생 실습실",page_icon="🎓",layout="centered")
st.title("🎓 ForenAI 학생 실습실")
token=st.query_params.get("assignment","")
q=public_questions(token)
if q is None:
    st.warning("유효한 과제 링크가 필요하거나 과제가 마감되었습니다. 교수자에게 문의하세요.")
    st.stop()
st.header(q["case_title"])
st.caption("난이도: "+{"easy":"초급","medium":"중급","hard":"고급"}.get(q["difficulty"],q["difficulty"]))
st.write(q["description"])
st.subheader("실습 목표")
st.write(q["objective"])
package=student_package(token)
if package is None:
    st.warning("과제가 마감되었습니다.")
    st.stop()
# Cache only non-secret evidence metadata in this student session.
package_key = "bridge_info_" + hashlib.sha256(package).hexdigest()
if package_key not in st.session_state:
    st.session_state[package_key] = launch_info(package)
filename, launch_uri = st.session_state[package_key]
st.download_button("학생용 실습 자료 ZIP 다운로드", data=package, file_name=filename, mime="application/zip")
st.subheader("Autopsy 자동 등록 및 실행 (Windows)")
with st.expander("최초 1회 연결 도구 설치"):
    st.download_button("ForenAI 연결 도구 다운로드", data=installer_package(),
                       file_name="ForenAI_Autopsy_Bridge.zip", mime="application/zip")
    st.write("신뢰하는 교수자가 제공한 설치 파일인지 확인한 후 ZIP을 압축 해제하고 Install_ForenAI.cmd를 한 번 실행하세요. 관리자 권한이나 Python은 필요하지 않습니다. Autopsy는 미리 설치해야 합니다.")
st.caption("위 실습 ZIP을 먼저 다운로드한 뒤 아래 버튼을 누르세요. Windows 연결 도구가 기본 다운로드 폴더에서 자료를 찾고, 확인 후 학생 PC에서 Autopsy를 엽니다.")
# Only a fixed scheme and a SHA-256 digest enter this component; no user HTML.
components.html(f"""<a href="{launch_uri}" target="_blank" rel="noopener noreferrer"
style="display:inline-block;background:#2563eb;color:white;padding:12px 18px;border-radius:8px;text-decoration:none;font:600 15px system-ui,sans-serif">
Autopsy 자동 등록 및 실행</a>""", height=56)
st.caption("브라우저의 외부 앱 열기 확인을 허용하세요. 다운로드 위치가 다르면 ZIP 또는 RAW를 선택하는 창이 나타납니다. 기존 Autopsy 창은 먼저 닫아 주세요.")
with st.expander("버튼이 작동하지 않을 때 / 기존 실행 방법"):
    st.code(launch_uri, language=None)
    st.write("Windows의 Win+R에 위 주소를 입력해 연결 도구 등록 여부를 확인할 수 있습니다. 브라우저에서 외부 앱 실행이 제한되면 아래 기존 ZIP을 이용하세요.")
    st.download_button("Autopsy 자동 등록 포함 실습 ZIP 다운로드", data=autopsy_package(package),
                       file_name="student_case_autopsy.zip", mime="application/zip")
    st.write("ZIP 전체를 압축 해제하고 Autopsy_Start.cmd를 실행하거나 Autopsy에서 New Case → Add Data Source → Disk Image or VM File → evidence.raw를 선택하세요.")
st.divider()
if st.session_state.get("receipt_"+token) is not None:
    review = st.session_state["receipt_"+token]
    st.success(f"제출 완료 · {review['total_score']:.2f} / 100점")
    st.info("점수는 교수자 화면에 저장되었습니다. 해설은 이 제출 세션에서만 확인할 수 있습니다.")
    st.subheader("문항별 채점 및 풀이")
    for i, item in enumerate(review["items"], 1):
        with st.expander(f"문제 {i} · {item['score']:.2f} / {item['max_score']:.2f}점", expanded=True):
            st.text(item["question"])
            st.write("정답 판정: " + ("정답" if item["value_correct"] else "오답") + " / 근거 판정: " + ("정확" if item["evidence_correct"] else "불일치"))
            st.caption("내 답안 / 내 근거")
            st.text(item["submitted_value"] or "미입력")
            st.text(item["submitted_evidence_type"] + " / " + item["submitted_evidence_reference"])
            st.caption("모범 정답 / 근거")
            st.code(str(item["expected_value"]), language=None)
            st.code(str(item["evidence_type"]) + " / " + str(item["evidence_reference"]), language=None)
            st.text(item["feedback"])
            if item["solution_steps"]:
                st.markdown("**단계별 AI 풀이**")
                for n, step in enumerate(item["solution_steps"], 1):
                    st.text(f"{n}. {step}")
                for label, key in (("해설", "explanation"), ("학습 개념", "learning_point"), ("분석 한계", "limitations")):
                    if item[key]:
                        st.markdown("**" + label + "**")
                        st.text(str(item[key]))
                st.caption("AI 생성 해설이며 실제 증거와 대조하세요.")
            else:
                st.info("AI 풀이가 생성되지 않은 사건입니다. 위 모범 정답과 근거를 확인하세요.")
    st.stop()
st.subheader("답안 제출")
st.caption("학번과 이름은 교수자 성적표에 저장됩니다. 학번당 한 번만 제출할 수 있습니다. 시간 답안에는 시간대를 포함하세요.")
with st.form("submission_"+token):
    sid=st.text_input("학번",max_chars=32)
    name=st.text_input("이름",max_chars=50)
    items=[]
    for i,item in enumerate(q["questions"]):
        st.markdown(f"**문제 {i+1}**")
        st.write(item["question"])
        items.append({"question_id":item["id"],
                      "submitted_value":st.text_input("답",key=f"{token}_{i}_v",max_chars=2000),
                      "evidence_type":st.text_input("근거 종류",key=f"{token}_{i}_t",max_chars=2000),
                      "evidence_reference":st.text_input("근거 식별자",key=f"{token}_{i}_r",max_chars=2000)})
        st.divider()
    confirmed=st.checkbox("학번과 답안을 확인했으며 최종 제출합니다.")
    sent=st.form_submit_button("제출 및 자동 채점",type="primary")
if sent:
    if not confirmed:
        st.warning("최종 제출 확인에 체크하세요.")
    else:
        try:
            score=submit_with_review(token,sid,name,items)
        except ValueError as e:
            st.error(str(e))
        except Exception:
            st.error("저장 중 오류가 발생했습니다. 교수자에게 문의하세요.")
        else:
            st.session_state["receipt_"+token]=score
            st.rerun()
