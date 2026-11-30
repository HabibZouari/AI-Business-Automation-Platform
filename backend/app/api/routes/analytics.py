"""Business Intelligence Center: metrics, KPIs, datasets, anomalies and reports."""
import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DB, CurrentUser, Manager, Operator
from app.core.rate_limit import client_ip
from app.models import KPI, Dataset, Report
from app.services import datasets as ds_svc
from app.services import metrics, reports
from app.services.anomalies import detect
from app.services.audit import audit
from app.services.storage import read_upload

router = APIRouter(tags=["analytics"])


def _range(start: Optional[date], end: Optional[date]):
    return metrics.to_range(start, end)


@router.get("/analytics/catalog")
def catalog(_: CurrentUser):
    return metrics.catalog_list()


@router.get("/analytics/overview")
def overview(db: DB, _: CurrentUser, start: Optional[date] = None, end: Optional[date] = None):
    s, e = _range(start, end)
    keys = [
        "emails_received", "emails_analyzed", "documents_processed", "invoice_value_processed", "workflow_executions", "workflow_success_rate",
        "agent_runs", "agent_success_rate", "approvals_requested", "avg_approval_hours", "tasks_completed", "time_saved_minutes", "tokens_used",
    ]
    snap = reports.snapshot(db, s, e)
    out = {}
    for k in keys:
        current = snap["current"].get(k) or metrics.compute(db, k, s, e)
        out[k] = {**current, "previous": snap["previous"].get(k), "change_pct": snap["change_pct"].get(k)}
    return {"period": snap["period"], "previous_period": snap["previous_period"], "metrics": out}


@router.get("/analytics/timeseries")
def timeseries(db: DB, _: CurrentUser, metric: list[str] = Query(...), start: Optional[date] = None, end: Optional[date] = None, granularity: str = "day"):
    s, e = _range(start, end)
    out = {}
    for key in metric[:8]:
        try:
            out[key] = metrics.timeseries(db, key, s, e, granularity)
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, str(exc))
    return {"granularity": granularity, "series": out}


@router.get("/analytics/breakdown")
def breakdown(db: DB, _: CurrentUser, metric: str, start: Optional[date] = None, end: Optional[date] = None):
    s, e = _range(start, end)
    try:
        return metrics.compute(db, metric, s, e)
    except KeyError as exc:
        raise HTTPException(422, str(exc))


@router.get("/analytics/workflows")
def workflow_performance(db: DB, _: CurrentUser, start: Optional[date] = None, end: Optional[date] = None):
    s, e = _range(start, end)
    return metrics.per_workflow_stats(db, s, e)


@router.get("/analytics/agents")
def agent_performance(db: DB, _: CurrentUser, start: Optional[date] = None, end: Optional[date] = None):
    s, e = _range(start, end)
    return metrics.per_agent_stats(db, s, e)


@router.get("/analytics/anomalies")
def anomalies(db: DB, _: CurrentUser, end: Optional[date] = None):
    _, e = _range(None, end)
    return detect(db, end_date=e, metric_keys=[m["key"] for m in metrics.catalog_list() if m["kind"] == "count"])


# --- KPIs ---------------------------------------------------------------------------------------


class KPIIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    description: str = Field("", max_length=1000)
    source: str = Field("metric", pattern="^(metric|dataset)$")
    metric: Optional[str] = None
    dataset_id: Optional[uuid.UUID] = None
    column: Optional[str] = Field(None, max_length=200)
    aggregation: str = Field("sum", pattern="^(sum|avg|count|min|max)$")
    unit: str = Field("", max_length=30)
    target: Optional[float] = None
    direction: str = Field("up", pattern="^(up|down)$")
    position: int = 0


def _validate_kpi(db, body: KPIIn) -> None:
    if body.source == "metric":
        m = metrics.CATALOG.get(body.metric or "")
        if not m or m.kind in ("breakdown",):
            raise HTTPException(422, "Choose a scalar metric from the catalog")
    else:
        ds = db.get(Dataset, body.dataset_id) if body.dataset_id else None
        if not ds:
            raise HTTPException(422, "Unknown dataset")
        if body.aggregation != "count" and body.column not in {c["name"] for c in ds.columns if c["type"] == "number"}:
            raise HTTPException(422, "Choose a numeric column of the dataset")


@router.get("/kpis")
def list_kpis(db: DB, _: CurrentUser, start: Optional[date] = None, end: Optional[date] = None, series: bool = True):
    s, e = _range(start, end)
    return [ds_svc.kpi_value(db, k, s, e, series) for k in db.scalars(select(KPI).order_by(KPI.position, KPI.created_at))]


@router.post("/kpis", status_code=201)
def create_kpi(body: KPIIn, request: Request, db: DB, user: Manager):
    _validate_kpi(db, body)
    kpi = KPI(**body.model_dump())
    db.add(kpi)
    db.flush()
    audit(db, "kpi.create", user=user, resource_type="kpi", resource_id=kpi.id, details=body.model_dump(mode="json"), ip=client_ip(request))
    db.commit()
    s, e = _range(None, None)
    return ds_svc.kpi_value(db, kpi, s, e)


@router.put("/kpis/{kpi_id}")
def update_kpi(kpi_id: uuid.UUID, body: KPIIn, db: DB, user: Manager):
    kpi = db.get(KPI, kpi_id)
    if not kpi:
        raise HTTPException(404, "KPI not found")
    _validate_kpi(db, body)
    for k, v in body.model_dump().items():
        setattr(kpi, k, v)
    db.commit()
    s, e = _range(None, None)
    return ds_svc.kpi_value(db, kpi, s, e)


@router.delete("/kpis/{kpi_id}", status_code=204)
def delete_kpi(kpi_id: uuid.UUID, db: DB, user: Manager):
    kpi = db.get(KPI, kpi_id)
    if not kpi:
        raise HTTPException(404, "KPI not found")
    db.delete(kpi)
    db.commit()


# --- datasets -------------------------------------------------------------------------------------


@router.get("/datasets")
def list_datasets(db: DB, _: CurrentUser):
    return [ds_svc.dataset_summary(db, d) for d in db.scalars(select(Dataset).order_by(Dataset.name))]


@router.post("/datasets", status_code=201)
async def upload_dataset(request: Request, db: DB, user: Operator, file: UploadFile = File(...), name: str = Form(..., min_length=2, max_length=200), description: str = Form(""), date_column: Optional[str] = Form(None)):
    if db.scalar(select(Dataset).where(Dataset.name == name)):
        raise HTTPException(409, "A dataset with this name already exists")
    content = await read_upload(file)
    try:
        ds = ds_svc.create_dataset(db, name, description, content, date_column or None, user.id)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    audit(db, "dataset.upload", user=user, resource_type="dataset", resource_id=ds.id, details={"rows": ds.row_count}, ip=client_ip(request))
    db.commit()
    return ds_svc.dataset_summary(db, ds)


@router.put("/datasets/{dataset_id}/rows")
async def replace_dataset_rows(dataset_id: uuid.UUID, request: Request, db: DB, user: Operator, file: UploadFile = File(...)):
    ds = db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(404, "Dataset not found")
    try:
        ds_svc.replace_rows(db, ds, await read_upload(file))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    audit(db, "dataset.replace", user=user, resource_type="dataset", resource_id=ds.id, details={"rows": ds.row_count}, ip=client_ip(request))
    db.commit()
    return ds_svc.dataset_summary(db, ds)


@router.get("/datasets/{dataset_id}")
def get_dataset(dataset_id: uuid.UUID, db: DB, _: CurrentUser):
    ds = db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(404, "Dataset not found")
    return {**ds_svc.dataset_summary(db, ds), "preview": ds_svc.preview(db, ds)}


@router.delete("/datasets/{dataset_id}", status_code=204)
def delete_dataset(dataset_id: uuid.UUID, request: Request, db: DB, user: Manager):
    ds = db.get(Dataset, dataset_id)
    if not ds:
        raise HTTPException(404, "Dataset not found")
    audit(db, "dataset.delete", user=user, resource_type="dataset", resource_id=ds.id, details={"name": ds.name}, ip=client_ip(request))
    db.delete(ds)
    db.commit()


# --- reports --------------------------------------------------------------------------------------


def _report_dict(r: Report, full: bool = False) -> dict:
    out = {
        "id": str(r.id),
        "title": r.title,
        "period_start": r.period_start,
        "period_end": r.period_end,
        "status": r.status,
        "source": r.source,
        "agent_run_id": str(r.agent_run_id) if r.agent_run_id else None,
        "created_at": r.created_at,
        "narrative": r.narrative if full else (r.narrative or "")[:300],
    }
    if full:
        out.update({"highlights": r.highlights, "recommendations": r.recommendations, "anomalies": r.anomalies, "metrics": r.metrics, "metric_rows": reports.metric_rows(r)})
    return out


@router.get("/reports")
def list_reports(db: DB, _: CurrentUser, limit: int = Query(50, ge=1, le=200)):
    return [_report_dict(r) for r in db.scalars(select(Report).order_by(Report.created_at.desc()).limit(limit))]


class ReportIn(BaseModel):
    start: date
    end: date
    title: Optional[str] = Field(None, max_length=300)


@router.post("/reports/generate", status_code=202)
def generate(body: ReportIn, request: Request, db: DB, user: Operator):
    if body.end < body.start:
        raise HTTPException(422, "end must be after start")
    s, e = metrics.to_range(body.start, body.end)
    report = reports.create_report(db, s, e, source="manual", user_id=user.id, title=body.title)
    audit(db, "report.generate", user=user, resource_type="report", resource_id=report.id, ip=client_ip(request))
    db.commit()
    return _report_dict(report)


@router.get("/reports/{report_id}")
def get_report(report_id: uuid.UUID, db: DB, _: CurrentUser):
    r = db.get(Report, report_id)
    if not r:
        raise HTTPException(404, "Report not found")
    return _report_dict(r, full=True)


@router.get("/reports/{report_id}/export")
def export_report(report_id: uuid.UUID, db: DB, _: CurrentUser, format: str = Query("md", pattern="^(md|csv|json|html)$")):
    r = db.get(Report, report_id)
    if not r:
        raise HTTPException(404, "Report not found")
    slug = f"nexus-report-{r.period_start.date()}-{r.period_end.date()}"
    headers = {"Content-Disposition": f'attachment; filename="{slug}.{format}"'}
    if format == "md":
        return PlainTextResponse(reports.to_markdown(r), media_type="text/markdown", headers=headers)
    if format == "csv":
        return PlainTextResponse(reports.to_csv(r), media_type="text/csv", headers=headers)
    if format == "html":
        return Response(reports.to_html(r), media_type="text/html", headers=headers)
    import json

    return Response(json.dumps(_report_dict(r, full=True), default=str, indent=2), media_type="application/json", headers=headers)
