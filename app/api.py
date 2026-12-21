from typing import Any, Dict, Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app.config import get_settings
from app.recorder import get_run, list_runs, record_run, replay_run

app = FastAPI(title="Agent Flight Recorder API")


class RunRequest(BaseModel):
    task: str
    budget: int
    caterer_name: Optional[str] = None
    fault_step: Optional[int] = None
    no_cache: bool = False


class ReplayRequest(BaseModel):
    from_step: int
    edited_tool_result: Optional[Dict[str, Any]] = None
    edited_field: Optional[str] = None
    no_cache: bool = False


@app.post("/runs")
def create_run(req: RunRequest) -> Dict[str, Any]:
    return record_run(
        task=req.task,
        budget=req.budget,
        caterer_name=req.caterer_name,
        fault_step=req.fault_step,
        no_cache=req.no_cache,
    )


@app.get("/runs")
def get_all_runs() -> Dict[str, Any]:
    cfg = get_settings()
    return {"runs": list_runs(cfg.db_path)}


@app.get("/runs/{run_id}")
def get_run_timeline(run_id: str) -> Dict[str, Any]:
    cfg = get_settings()
    run = get_run(cfg.db_path, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@app.post("/runs/{run_id}/replay")
def replay_existing_run(run_id: str, req: ReplayRequest) -> Dict[str, Any]:
    cfg = get_settings()
    try:
        return replay_run(
            db_path=cfg.db_path,
            parent_run_id=run_id,
            from_step=req.from_step,
            edited_tool_result=req.edited_tool_result,
            edited_field=req.edited_field,
            no_cache=req.no_cache,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
