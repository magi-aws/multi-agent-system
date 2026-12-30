"""Build chat turns from the real questions and results of a run."""

import re
import unicodedata


def reply_language(request, answers):
    """Standalone runs lack the app's conversation, including intervening advice."""
    # Ignore fixed option values, which may contain both languages.
    texts = [request]
    for answer in answers:
        text = answer["value"]
        if answer["question_id"] in ("website_size", "website_delivery") and " / " in text:
            continue
        if answer["question_id"] in ("ec2_access", "public_ip_conflict") and text.endswith("cô lập, không inbound, không NAT"):
            continue
        texts.append(text)
    for text in reversed(texts):
        text = re.sub(r"\b\w+(?:[./-]\w+)+\b", " ", text)
        clean = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()).replace("đ", "d")
                        if not unicodedata.combining(c))
        if re.search(r"\b(?:(?:reply|respond|answer|switch) (?:in |to )?english|tra loi (?:bang )?tieng anh)\b", clean):
            return "en"
        if re.search(r"[à-ãè-êìíò-õùúýăđĩũơưạ-ỹ]", unicodedata.normalize("NFC", text.casefold())) or re.search(
            r"\b(?:toi|tui|minh|muon|cua|tao|khong|xay dung|giup|nhe|nho|chay|trien khai|"
            r"la gi|the nao|giai thich|khu vuc|rieng tu|cong khai|chuan bi|su dung|tieng viet|vietnamese|sinh|bat versioning|mot bucket|chon|ung dung|trang web|"
            r"lam|cai|dung|duoc|nha|voi|gium|vay|roi|nhung)\b", clean
        ):
            return "vi"
        if re.search(r"\b(?:create|generate|build|deploy|host|publish|i want|i need|what|which|where|why|how|"
                     r"please|design|explain|i choose|i prefer|use|change|run|my website|the server|it is|this is|we need|we want)\b", clean):
            return "en"
    return "en"


def _error_message(error, language):
    """Keep diagnostics on the run. Chat uses safe, localized explanations."""
    messages = {
        "UNSUPPORTED_REQUIREMENT": ("The current AWS catalog does not cover this request.",
                                    "Danh mục AWS hiện tại chưa hỗ trợ yêu cầu này."),
        "UNSUPPORTED_SCOPE": ("The generator supports one region at a time.",
                              "Bộ sinh mã chỉ hỗ trợ một khu vực mỗi lần."),
        "MODEL_UNAVAILABLE": ("The model provider is unavailable. Please try again.",
                              "Mô hình AI đang bận. Bạn thử lại sau ít phút nhé."),
        "MODEL_OUTPUT_INVALID": ("The model returned incomplete information. Please rephrase your request.",
                                 "Mô hình trả về thông tin chưa đầy đủ. Hãy diễn đạt lại yêu cầu."),
        "TERRAFORM_CHECK_FAILED": ("Terraform did not pass the required checks.",
                                   "Terraform chưa vượt qua các bước kiểm tra bắt buộc."),
        "VALIDATOR_UNAVAILABLE": ("Terraform CLI or its local provider files are unavailable.",
                                  "Chưa có Terraform CLI hoặc các tệp provider cần thiết."),
    }
    if error.get("code") == "UNSUPPORTED_REQUIREMENT":
        from .coverage import explain
        if named := explain(error.get("message", ""), language):
            return named
    en, vi = messages.get(error.get("code"), ("I could not complete this request.", "Có trục trặc nên mình chưa làm xong được. Bạn thử lại giúp mình nhé."))
    return vi if language == "vi" else en


def assistant_turn(run: dict, language=None) -> dict | None:
    language = language or run.get("reply_language") or reply_language(run.get("text", ""), run.get("answers", []))
    reply = {"role": "assistant", "language": language}
    status = run["status"]
    if status == 'SUCCEEDED' and run.get('assistant_message'):
        return {**reply, 'kind': 'text', 'text': run['assistant_message']}
    if status == "WAITING_FOR_INPUT":
        questions = run.get("question_set", {}).get("questions", [])
        if questions:
            return {**reply, "kind": "question", "question": questions[0]}
    if status == "FAILED":
        error = run.get("error", {})
        return {**reply, "kind": "error", "error": {**error, "message": _error_message(error, language)}}
    if status == "SUCCEEDED":
        checks = {check["id"]: check for check in run.get("report", {}).get("checks", [])}
        required = [check for check in checks.values() if check["required"]]
        selected = checks.get("catalog.workloads", {}).get("expected", [])
        return {
            **reply,
            "kind": "result",
            "region": checks.get("aws.region", {}).get("expected"),
            "workloads": [name for name, present in zip(("vpc", "ec2", "s3"), selected) if present],
            "passed": sum(check["status"] == "PASS" for check in required),
            "required": len(required),
        }
    return None


def conversation(run: dict) -> list[dict]:
    if "messages" in run:
        return run["messages"]
    messages = [{"role": "user", "text": run["text"]}]
    messages.extend({"role": "user", "text": answer["value"]} for answer in run.get("answers", []))
    reply = assistant_turn(run)
    if reply is not None:
        messages.append(reply)
    return messages
