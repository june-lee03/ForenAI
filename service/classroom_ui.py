"""Teacher-only distribution and grade dashboard."""
import io
from service.public_links import assignment_url
import streamlit as st
from openpyxl import Workbook
from service.classroom import assignments, scores, close_assignment, delete_assignment, active_token_for_case
from service.auto_public import SERVER, publish_case

def publish_and_display(root):
    try:
        with st.spinner("학생 서버 시작 및 외부 HTTPS 주소 발급 중…"):
            token, link = publish_case(root)
        st.session_state["classroom_selected"] = token
        st.success("학생용 과제 링크 발급 완료")
        st.code(link, language=None)
        st.caption("학생에게 이 링크만 보내세요. 교수 PC와 프로그램을 켜 두세요.")
        return True
    except Exception as exc:
        st.warning(f"사건 자료는 보존되었습니다. 외부 배포 실패: {exc}")
        st.info("결과·채점 화면에서 외부 링크 발급을 다시 시도할 수 있습니다.")
        return False


def render(root, mock_mode):
    st.divider()
    st.subheader("4. 학생용 웹 배포 · 성적 관리")
    st.caption("교수자 전용 · 학생은 별도 8502 포트에서 접속합니다.")
    if mock_mode:
        st.warning("Mock 사건은 배포할 수 없습니다.")
        return
    st.caption("외부 인터넷 배포 · 학생은 브라우저 링크만 사용합니다. 가상 학번/이름으로 테스트하세요. 제출 직후 학생에게 정답과 풀이가 공개되는 연습용 과제입니다.")
    if st.button("현재 사건의 외부 링크 자동 발급 / 재연결",key=f"publish_{root.name}"):
        publish_and_display(root)
    base = SERVER.current()
    if base:
        st.success("학생용 서버 및 외부 터널 실행 중")
        if st.button("학생용 외부 서버 중지", key="stop_public"):
            SERVER.stop()
            st.rerun()
    else:
        st.info("외부 서버가 중지되어 있습니다. 위 버튼으로 발급/재연결하세요.")
    rows=assignments()
    if not rows:
        st.info("아직 생성된 과제가 없습니다.")
        return
    by_id={r["token"]:r for r in rows}
    tokens=list(by_id)
    if st.session_state.get("classroom_selected") not in tokens:
        st.session_state["classroom_selected"]=active_token_for_case(root.name) or tokens[0]
    token=st.selectbox("관리할 과제 (전체 사건)",tokens,key="classroom_selected",format_func=lambda t: f"{by_id[t]['title']} · {by_id[t]['created'][:16]} · {'배포 중' if by_id[t]['active'] else '마감'} · {t[:6]}")
    if base and by_id[token]["active"]:
        st.code(assignment_url(base,token),language=None)
    st.caption("학생에게 위 링크만 공유하세요. 교수자 포트 8501은 공개하지 마세요.")
    if st.button("성적 새로고침",key="refresh_scores"):
        pass
    records=scores(token)
    st.metric("제출 인원",len(records))
    if records:
        st.metric("평균 점수",f"{sum(r['score'] for r in records)/len(records):.2f}")
        display=[{"학번":r["student_id"],"이름":r["name"],"점수":r["score"],"제출 시각(UTC)":r["submitted"]} for r in records]
        st.dataframe(display,hide_index=True,use_container_width=True)
        wb=Workbook(); ws=wb.active; ws.title="성적"
        ws.append(["학번","이름","점수","제출 시각(UTC)"])
        for r in records:
            ws.append([r["student_id"],r["name"],r["score"],r["submitted"]])
            # Keep user-controlled strings as plain text, not spreadsheet formulas.
            for col in (1,2,4):
                ws.cell(ws.max_row,col).data_type="s"
        out=io.BytesIO(); wb.save(out)
        st.download_button("성적표 Excel 다운로드",out.getvalue(),"ForenAI_scores.xlsx","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    else:
        st.info("제출된 답안이 없습니다.")
    if by_id[token]["active"] and st.button("과제 마감",key="close_classroom"):
        close_assignment(token); st.rerun()
    with st.expander("과제 및 성적 영구 삭제"):
        confirm=st.checkbox("과제와 모든 성적을 삭제합니다.",key="delete_confirm_"+token)
        if st.button("영구 삭제",disabled=not confirm,key="delete_"+token):
            delete_assignment(token); st.rerun()
