"""Shared run limits, response shapes and domain errors."""

from .conversation import conversation

TERMINAL = {"SUCCEEDED", "FAILED"}
MAX_REQUEST_LENGTH = 8000
MAX_ANSWERS = 128


class RequestError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


def submission(run):
    return {key: run[key] for key in ("run_id", "status", "run_version")}


def snapshot(run):
    keys = (
        "run_id",
        "run_version",
        "status",
        "stage",
        "requirements",
        "question_set",
        "assumptions",
        "report",
        "error",
        "execution",
        "activity",
    )
    result = {key: run[key] for key in keys if key in run}
    if run.get("draft_source"):
        result["draft_source"] = run["draft_source"]
    result["messages"] = conversation(run)
    if run["status"] == "SUCCEEDED":
        base = f"/api/v1/runs/{run['run_id']}/artifacts/"
        result["artifacts"] = {name: base + name for name in run["files"]}
        result["artifacts"]["terraform.zip"] = base + "terraform.zip"
        if "template.yaml" in run["files"]:
            result["artifacts"]["cloudformation.zip"] = base + "cloudformation.zip"
    return result
