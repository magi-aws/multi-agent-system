"""Run the FastAPI service with python -m iac_agent."""

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv
import uvicorn

from .api import create_app
from .service import RunService, RunStore
from .storage import configured_database
from .telemetry import configured_telemetry
from .workflow import configured_workflow


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="Bind address; use 0.0.0.0 inside a container.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default=os.getenv("IAC_DATABASE", ".iac-agent/runs.sqlite"))
    args = parser.parse_args()
    if os.getenv("IAC_ENVIRONMENT") in {"staging", "production"}:
        if not os.getenv("IAC_API_TOKEN") or os.getenv("IAC_DEPLOYMENT_ENABLED", "0") != "0":
            parser.error("An authenticated engine with Terraform deployment disabled is required.")
        if (os.getenv("IAC_LLM_PROVIDER") != "sagemaker"
                or os.getenv("IAC_INTAKE_LLM_PROVIDER", "sagemaker") != "sagemaker"):
            parser.error("Generation and intake must use SageMaker.")
    try:
        workflow = configured_workflow()
        service = RunService(RunStore(configured_database(args.db)), workflow, telemetry=configured_telemetry())
    except (OSError, ValueError) as error:
        parser.error(str(error))
    app = create_app(service, origin=os.getenv("IAC_ALLOWED_ORIGIN"), token=os.getenv("IAC_API_TOKEN"))
    print(f"IaC API | provider={workflow.provider} | profile={workflow.validation}", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, workers=1, access_log=False)


if __name__ == "__main__":
    main()
