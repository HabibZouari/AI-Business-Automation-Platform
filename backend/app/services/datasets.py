"""Business datasets (CSV uploads) and custom KPI evaluation.

Datasets let each business bring its own operational data (sales, tickets, inventory...).
Rows are stored as JSONB with a parsed date column; KPIs aggregate a numeric column over a
date range. Aggregations are done in SQL with whitelisted functions only.
"""
import csv
import io
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import Numeric, cast, delete, func, select
from sqlalchemy.orm import Session

from app.models import KPI, Dataset, DatasetRow
from app.services import metrics

NUMBER_RE = re.compile(r"^-?\d+(\.\d+)?$")
AGGREGATIONS = {"sum": func.sum, "avg": func.avg, "min": func.min, "max": func.max}
MAX_ROWS = 200_000


def _parse_number(value: str) -> Optional[float]:
    v = value.strip().replace(",", "").replace("$", "").replace("€", "").replace("£", "")
    return float(v) if NUMBER_RE.match(v) else None


def _parse_date(value: str) -> Optional[datetime]:
    v = value.strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(v[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_csv(content: bytes) -> tuple[list[dict], list[dict]]:
    text = content.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    if not reader.fieldnames:
        raise ValueError("CSV has no header row")
    names = [n.strip() for n in reader.fieldnames if n and n.strip()]
    rows = []
    for i, raw in enumerate(reader):
        if i >= MAX_ROWS:
            raise ValueError(f"CSV exceeds {MAX_ROWS} rows")
        rows.append({k.strip(): (v or "").strip() for k, v in raw.items() if k and k.strip()})
    if not rows:
        raise ValueError("CSV has no data rows")
    columns = []
    for name in names:
        values = [r.get(name, "") for r in rows if r.get(name, "")][:500]
        if values and all(_parse_number(v) is not None for v in values):
            kind = "number"
        elif values and all(_parse_date(v) is not None for v in values):
            kind = "date"
        else:
            kind = "text"
        columns.append({"name": name, "type": kind})
    return columns, rows


def create_dataset(db: Session, name: str, description: str, content: bytes, date_column: Optional[str], user_id: Optional[uuid.UUID]) -> Dataset:
    columns, rows = parse_csv(content)
    date_cols = [c["name"] for c in columns if c["type"] == "date"]
    if date_column and date_column not in date_cols:
        raise ValueError(f"'{date_column}' is not a date column (date columns: {', '.join(date_cols) or 'none'})")
    date_column = date_column or (date_cols[0] if date_cols else None)
    ds = Dataset(name=name, description=description, columns=columns, date_column=date_column, row_count=len(rows), uploaded_by=user_id)
    db.add(ds)
    db.flush()
    number_cols = {c["name"] for c in columns if c["type"] == "number"}
    batch = []
    for r in rows:
        data: dict[str, Any] = {}
        for k, v in r.items():
            data[k] = _parse_number(v) if k in number_cols and v else (v or None)
        batch.append({"dataset_id": ds.id, "row_date": _parse_date(r[date_column]) if date_column and r.get(date_column) else None, "data": data})
        if len(batch) >= 2000:
            db.execute(DatasetRow.__table__.insert(), batch)
            batch = []
    if batch:
        db.execute(DatasetRow.__table__.insert(), batch)
    return ds


def replace_rows(db: Session, ds: Dataset, content: bytes) -> Dataset:
    db.execute(delete(DatasetRow).where(DatasetRow.dataset_id == ds.id))
    columns, rows = parse_csv(content)
    number_cols = {c["name"] for c in columns if c["type"] == "number"}
    ds.columns = columns
    if ds.date_column not in {c["name"] for c in columns if c["type"] == "date"}:
        ds.date_column = next((c["name"] for c in columns if c["type"] == "date"), None)
    ds.row_count = len(rows)
    payload = [
        {
            "dataset_id": ds.id,
            "row_date": _parse_date(r[ds.date_column]) if ds.date_column and r.get(ds.date_column) else None,
            "data": {k: (_parse_number(v) if k in number_cols and v else (v or None)) for k, v in r.items()},
        }
        for r in rows
    ]
    for i in range(0, len(payload), 2000):
        db.execute(DatasetRow.__table__.insert(), payload[i : i + 2000])
    return ds


def _value_expr(column: str):
    return cast(DatasetRow.data[column].astext, Numeric)


def aggregate(db: Session, ds: Dataset, column: Optional[str], aggregation: str, start: datetime, end: datetime, filters: Optional[dict] = None) -> Optional[float]:
    stmt = select(func.count() if aggregation == "count" else AGGREGATIONS[aggregation](_value_expr(column))).where(DatasetRow.dataset_id == ds.id)
    if aggregation != "count":
        if column not in {c["name"] for c in ds.columns if c["type"] == "number"}:
            raise ValueError(f"'{column}' is not a numeric column")
        stmt = stmt.where(DatasetRow.data[column].astext.op("~")(r"^-?[0-9]+(\.[0-9]+)?$"))
    if ds.date_column:
        stmt = stmt.where(DatasetRow.row_date >= start, DatasetRow.row_date <= end)
    for key, value in (filters or {}).items():
        stmt = stmt.where(DatasetRow.data[key].astext == str(value))
    value = db.scalar(stmt)
    return round(float(value), 2) if value is not None else None


def aggregate_series(db: Session, ds: Dataset, column: Optional[str], aggregation: str, start: datetime, end: datetime) -> list[dict]:
    if not ds.date_column:
        return []
    bucket = func.date_trunc("day", DatasetRow.row_date).label("bucket")
    agg = func.count() if aggregation == "count" else AGGREGATIONS[aggregation](_value_expr(column))
    stmt = select(bucket, agg).where(DatasetRow.dataset_id == ds.id, DatasetRow.row_date >= start, DatasetRow.row_date <= end)
    if aggregation != "count":
        stmt = stmt.where(DatasetRow.data[column].astext.op("~")(r"^-?[0-9]+(\.[0-9]+)?$"))
    rows = db.execute(stmt.group_by(bucket).order_by(bucket)).all()
    return [{"date": r[0].date().isoformat(), "value": round(float(r[1]), 2) if r[1] is not None else None} for r in rows]


def kpi_value(db: Session, kpi: KPI, start: datetime, end: datetime, with_series: bool = True) -> dict:
    span = end - start
    prev_start, prev_end = start - span, start
    series: list[dict] = []
    if kpi.source == "metric":
        current = metrics.compute(db, kpi.metric, start, end).get("value")
        previous = metrics.compute(db, kpi.metric, prev_start, prev_end).get("value")
        unit = kpi.unit or metrics.CATALOG[kpi.metric].unit
        if with_series:
            try:
                series = metrics.timeseries(db, kpi.metric, start, end)
            except ValueError:
                series = []
    else:
        ds = db.get(Dataset, kpi.dataset_id)
        if ds is None:
            return {"id": str(kpi.id), "name": kpi.name, "error": "Dataset was deleted"}
        current = aggregate(db, ds, kpi.column, kpi.aggregation, start, end)
        previous = aggregate(db, ds, kpi.column, kpi.aggregation, prev_start, prev_end)
        unit = kpi.unit
        if with_series:
            series = aggregate_series(db, ds, kpi.column, kpi.aggregation, start, end)
    change = round(100.0 * (current - previous) / previous, 1) if isinstance(current, (int, float)) and isinstance(previous, (int, float)) and previous else None
    on_target = None
    if kpi.target is not None and isinstance(current, (int, float)):
        on_target = current >= kpi.target if kpi.direction == "up" else current <= kpi.target
    return {
        "id": str(kpi.id),
        "name": kpi.name,
        "description": kpi.description,
        "source": kpi.source,
        "metric": kpi.metric,
        "dataset_id": str(kpi.dataset_id) if kpi.dataset_id else None,
        "column": kpi.column,
        "aggregation": kpi.aggregation,
        "unit": unit,
        "target": kpi.target,
        "direction": kpi.direction,
        "value": current,
        "previous": previous,
        "change_pct": change,
        "on_target": on_target,
        "series": series,
    }


def dataset_summary(db: Session, ds: Dataset) -> dict:
    span = db.execute(select(func.min(DatasetRow.row_date), func.max(DatasetRow.row_date)).where(DatasetRow.dataset_id == ds.id)).one()
    return {
        "id": str(ds.id),
        "name": ds.name,
        "description": ds.description,
        "columns": ds.columns,
        "date_column": ds.date_column,
        "row_count": ds.row_count,
        "first_date": span[0],
        "last_date": span[1],
        "created_at": ds.created_at,
    }


def preview(db: Session, ds: Dataset, limit: int = 20) -> list[dict]:
    rows = db.scalars(select(DatasetRow).where(DatasetRow.dataset_id == ds.id).order_by(DatasetRow.row_date.desc().nulls_last(), DatasetRow.id).limit(limit)).all()
    return [r.data for r in rows]
