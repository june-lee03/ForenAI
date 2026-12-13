from pathlib import PurePosixPath


def analyze_final_evidence(scenario):

    active_files = {}
    recycled_files = {}
    action_results = {}

    next_file_id = 1

    for action in scenario["actions"]:

        action_id = action["id"]
        action_type = action["action"]
        path = action["path"].casefold()

        if action_type == "create":

            file_id = next_file_id
            next_file_id += 1

            active_files[path] = file_id

            result_path = path

        elif action_type == "copy":

            destination = action["destination"].casefold()

            file_id = next_file_id
            next_file_id += 1

            active_files[destination] = file_id

            result_path = destination

        elif action_type in {"move", "rename"}:

            destination = action["destination"].casefold()

            file_id = active_files.pop(path)

            active_files[destination] = file_id

            result_path = destination

        elif action_type == "recycle":

            file_id = active_files.pop(path)

            recycled_files[action_id] = {
                "file_id": file_id,
                "original_path": path
            }

            result_path = path

        else:

            raise ValueError(
                f"지원하지 않는 작업: {action_type}"
            )

        action_results[action_id] = {
            "action": action_type,
            "file_id": file_id,
            "path": result_path
        }

    return {
        "active_files": active_files,
        "recycled_files": recycled_files,
        "action_results": action_results
    }


def validate_evidence_visibility(scenario):

    evidence = analyze_final_evidence(scenario)

    active_files = evidence["active_files"]
    action_results = evidence["action_results"]

    final_paths = {
        file_id: path
        for path, file_id in active_files.items()
    }

    for question in scenario["questions"]:

        question_id = question["id"]
        action_id = question["action_id"]
        answer_type = question["answer_type"]

        result = action_results[action_id]

        action_type = result["action"]
        file_id = result["file_id"]
        original_path = result["path"]

        # 휴지통 이동 기록은 별도의 증거를 사용한다.
        if action_type == "recycle":
            continue

        # 최종 파일이 남아 있는지 검사
        if file_id not in final_paths:

            raise ValueError(
                f"문제 {question_id}: 조사 대상 파일이 "
                "최종 파일 시스템에 남아 있지 않습니다. "
                "휴지통 이동 작업 또는 현재 남아 있는 "
                "파일을 참조하도록 수정하세요."
            )

        final_path = final_paths[file_id]

        if answer_type == "filepath":

            if original_path != final_path:

                raise ValueError(
                    f"문제 {question_id}: 중간 작업 경로는 "
                    "최종 증거에서 확인하기 어렵습니다. "
                    "최종 저장 경로가 남아 있는 "
                    "작업을 참조하세요."
                )

        elif answer_type == "filename":

            original_name = PurePosixPath(
                original_path
            ).name

            final_name = PurePosixPath(
                final_path
            ).name

            if original_name != final_name:

                raise ValueError(
                    f"문제 {question_id}: 이전 파일명은 "
                    "최종 증거에서 확인하기 어렵습니다. "
                    "최종 파일명을 확인할 수 있는 "
                    "작업을 참조하세요."
                )

        elif answer_type == "timestamp":

            if action_type != "create":

                raise ValueError(
                    f"문제 {question_id}: 지원하지 않는 "
                    "시간 정보입니다."
                )

            if original_path != final_path:

                raise ValueError(
                    f"문제 {question_id}: 생성 이후 경로가 "
                    "변경된 파일의 생성 시각은 현재 "
                    "시스템에서 확실하게 검증하기 어렵습니다."
                )

    return scenario