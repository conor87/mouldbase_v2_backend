from datetime import date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func

from db.database import db_dependency
from models.changeovers import Changeover
from models.mould import Mould
from models.service import ServiceLog, ServiceShiftReport, ServiceShiftReportMould, ServiceWorkstation
from models.user import Users
from routers.auth import admin_required, get_current_user

router = APIRouter(prefix="/service-shift-reports", tags=["service-shift-reports"])

STOP_SERVICE_STATUSES = {"Koniec działań", "Przejęcie stanowiska", "Wylogowanie"}


class ReportChoice(BaseModel):
    item_type: Literal["changeover", "service"]
    item_id: str
    remaining_hours: int | None = Field(default=None, ge=1, le=8)
    is_completed: bool = False

    @model_validator(mode="after")
    def one_choice(self):
        if self.is_completed == (self.remaining_hours is not None):
            raise ValueError("Wybierz 1–8 godzin albo zakończenie (+).")
        return self


class ReportMould(BaseModel):
    role: Literal["from", "to", "serviced"]
    mould_id: int | None = None
    mould_number: str


class ShiftItem(BaseModel):
    item_type: str
    item_id: str
    title: str
    moulds: list[ReportMould] = []
    workstation_names: str | None = None
    remaining_hours: int | None = None
    is_completed: bool = False
    czy_zatwierdzony: bool = False


class CurrentShift(BaseModel):
    shift_started_at: datetime | None
    items: list[ShiftItem]


class ReportRead(BaseModel):
    id: int
    report_date: date
    shift_started_at: datetime
    operator_id: int
    operator_name: str
    item_type: str
    item_id: str
    title: str
    moulds: list[ReportMould]
    workstation_names: str | None
    remaining_hours: int | None
    is_completed: bool
    czy_zatwierdzony: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


def active_shift_start(db, operator_id: int, report_date: date | None = None) -> datetime:
    # Keep all work from today available after the operator logs in again.
    day = report_date or date.today()
    if day > date.today():
        raise HTTPException(status_code=422, detail="Nie można sporządzić raportu z przyszłego dnia.")
    return datetime.combine(day, time.min)


def shift_items(db, username: str, started_at: datetime) -> list[ShiftItem]:
    now = datetime.now()
    logs = (
        db.query(ServiceLog)
        .filter(
            ServiceLog.operator == username,
            ServiceLog.created_at >= started_at.isoformat(timespec="seconds"),
            ServiceLog.created_at < (started_at + timedelta(days=1)).isoformat(timespec="seconds"),
            ServiceLog.created_at <= now.isoformat(),
        )
        .order_by(ServiceLog.created_at, ServiceLog.id)
        .all()
    )
    items = {}
    for log in logs:
        try:
            logged_at = datetime.fromisoformat(log.created_at)
            if not started_at <= logged_at < started_at + timedelta(days=1) or logged_at > now:
                continue
        except (TypeError, ValueError):
            continue

        if log.status_changeover and log.mes_activ_changeover_id:
            key = ("changeover", str(log.mes_activ_changeover_id))
        elif log.status_service and log.status_service not in STOP_SERVICE_STATUSES and log.mould_number:
            key = ("service", log.mould_number.strip().upper())
        else:
            continue
        if key not in items:
            items[key] = {"workstation_ids": set()}
        if log.workstation_id:
            items[key]["workstation_ids"].add(log.workstation_id)

    if not items:
        return []

    changeover_ids = [int(item_id) for item_type, item_id in items if item_type == "changeover"]
    changeovers = {row.id: row for row in db.query(Changeover).filter(Changeover.id.in_(changeover_ids)).all()} if changeover_ids else {}
    mould_ids = {mould_id for row in changeovers.values() for mould_id in (row.from_mould_id, row.to_mould_id)}
    moulds = {row.id: row.mould_number for row in db.query(Mould.id, Mould.mould_number).filter(Mould.id.in_(mould_ids)).all()} if mould_ids else {}
    service_numbers = {item_id for item_type, item_id in items if item_type == "service"}
    service_moulds = {
        row.mould_number.upper(): row
        for row in db.query(Mould.id, Mould.mould_number).filter(func.upper(Mould.mould_number).in_(service_numbers)).all()
    } if service_numbers else {}
    workstation_ids = {ws_id for item in items.values() for ws_id in item["workstation_ids"]}
    workstations = {row.id: row.nazwa_stanowiska for row in db.query(ServiceWorkstation.id, ServiceWorkstation.nazwa_stanowiska).filter(ServiceWorkstation.id.in_(workstation_ids)).all()} if workstation_ids else {}

    result = []
    for (item_type, item_id), data in items.items():
        if item_type == "changeover":
            changeover = changeovers.get(int(item_id))
            if changeover:
                report_moulds = [
                    ReportMould(role="from", mould_id=changeover.from_mould_id, mould_number=moulds.get(changeover.from_mould_id, f"#{changeover.from_mould_id}")),
                    ReportMould(role="to", mould_id=changeover.to_mould_id, mould_number=moulds.get(changeover.to_mould_id, f"#{changeover.to_mould_id}")),
                ]
            else:
                report_moulds = []
            title = f"Przezbrojenie #{item_id}"
        else:
            mould = service_moulds.get(item_id)
            report_moulds = [ReportMould(role="serviced", mould_id=mould.id if mould else None, mould_number=mould.mould_number if mould else item_id)]
            title = "Serwis formy"
        names = sorted(workstations[ws_id] for ws_id in data["workstation_ids"] if ws_id in workstations)
        result.append(ShiftItem(
            item_type=item_type,
            item_id=item_id,
            title=title,
            moulds=report_moulds,
            workstation_names=", ".join(names) or None,
        ))
    return result


def report_payload(report, username: str) -> ReportRead:
    return ReportRead(
        id=report.id,
        report_date=report.report_date,
        shift_started_at=report.shift_started_at,
        operator_id=report.operator_id,
        operator_name=username,
        item_type=report.item_type,
        item_id=report.item_id,
        title=report.title,
        moulds=[ReportMould.model_validate({"role": row.role, "mould_id": row.mould_id, "mould_number": row.mould_number}) for row in report.moulds],
        workstation_names=report.workstation_names,
        remaining_hours=report.remaining_hours,
        is_completed=report.is_completed,
        czy_zatwierdzony=report.czy_zatwierdzony,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


def sync_report_moulds(report: ServiceShiftReport, moulds: list[ReportMould]) -> None:
    existing = {row.role: row for row in report.moulds}
    for mould in moulds:
        row = existing.get(mould.role)
        if row is None:
            report.moulds.append(ServiceShiftReportMould(
                role=mould.role, mould_id=mould.mould_id, mould_number=mould.mould_number,
            ))
        else:
            row.mould_id = mould.mould_id
            row.mould_number = mould.mould_number


@router.get("/current", response_model=CurrentShift)
def current_shift(db: db_dependency, user=Depends(get_current_user), report_date: date | None = Query(None)):
    started_at = active_shift_start(db, user["id"], report_date)
    if started_at is None:
        return CurrentShift(shift_started_at=None, items=[])
    items = shift_items(db, user["username"], started_at)
    saved = {
        (report.item_type, report.item_id): report
        for report in db.query(ServiceShiftReport).filter(
            ServiceShiftReport.operator_id == user["id"],
            ServiceShiftReport.report_date == started_at.date(),
        ).order_by(ServiceShiftReport.shift_started_at).all()
    }
    for item in items:
        report = saved.get((item.item_type, item.item_id))
        if report:
            item.remaining_hours = report.remaining_hours
            item.is_completed = report.is_completed
            item.czy_zatwierdzony = report.czy_zatwierdzony
            item.workstation_names = item.workstation_names or report.workstation_names
            if not item.moulds:
                item.moulds = [ReportMould(role=row.role, mould_id=row.mould_id, mould_number=row.mould_number) for row in report.moulds]
    return CurrentShift(shift_started_at=started_at, items=items)


@router.put("/current", response_model=ReportRead)
def save_choice(payload: ReportChoice, db: db_dependency, user=Depends(get_current_user), report_date: date | None = Query(None)):
    started_at = active_shift_start(db, user["id"], report_date)
    if started_at is None:
        raise HTTPException(status_code=409, detail="Brak aktywnej sesji MES.")
    item = next((row for row in shift_items(db, user["username"], started_at)
                 if (row.item_type, row.item_id) == (payload.item_type, payload.item_id)), None)
    if item is None:
        raise HTTPException(status_code=403, detail="Zlecenie nie należy do czynności operatora z wybranego dnia.")
    approved = db.query(ServiceShiftReport.id).filter(
        ServiceShiftReport.operator_id == user["id"],
        ServiceShiftReport.report_date == started_at.date(),
        ServiceShiftReport.czy_zatwierdzony.is_(True),
    ).first()
    if approved:
        raise HTTPException(status_code=409, detail="Raport został już zatwierdzony.")

    report = db.query(ServiceShiftReport).filter(
        ServiceShiftReport.operator_id == user["id"],
        ServiceShiftReport.report_date == started_at.date(),
        ServiceShiftReport.item_type == item.item_type,
        ServiceShiftReport.item_id == item.item_id,
    ).order_by(ServiceShiftReport.shift_started_at.desc()).first()
    if report is None:
        report = ServiceShiftReport(
            report_date=started_at.date(), shift_started_at=started_at,
            operator_id=user["id"], item_type=item.item_type, item_id=item.item_id,
        )
        db.add(report)
    report.title = item.title
    sync_report_moulds(report, item.moulds)
    report.workstation_names = item.workstation_names or report.workstation_names
    report.remaining_hours = payload.remaining_hours
    report.is_completed = payload.is_completed
    db.commit()
    db.refresh(report)
    return report_payload(report, user["username"])


@router.post("/current/confirm", response_model=CurrentShift)
def confirm_current_report(db: db_dependency, user=Depends(get_current_user), report_date: date | None = Query(None)):
    started_at = active_shift_start(db, user["id"], report_date)
    if started_at is None:
        raise HTTPException(status_code=409, detail="Brak aktywnej sesji MES.")
    items = shift_items(db, user["username"], started_at)
    if not items:
        raise HTTPException(status_code=409, detail="Brak zleceń do zatwierdzenia.")
    reports = db.query(ServiceShiftReport).filter(
        ServiceShiftReport.operator_id == user["id"],
        ServiceShiftReport.report_date == started_at.date(),
    ).all()
    saved = {(row.item_type, row.item_id): row for row in reports}
    if any((item.item_type, item.item_id) not in saved for item in items):
        raise HTTPException(status_code=409, detail="Wybierz deklarację dla każdego zlecenia.")
    for item in items:
        report = saved[(item.item_type, item.item_id)]
        report.czy_zatwierdzony = True
        sync_report_moulds(report, item.moulds)
        report.workstation_names = item.workstation_names or report.workstation_names
    db.commit()
    return current_shift(db, user, report_date)


@router.post("/current/unconfirm", response_model=CurrentShift)
def unconfirm_current_report(db: db_dependency, user=Depends(get_current_user), report_date: date | None = Query(None)):
    started_at = active_shift_start(db, user["id"], report_date)
    if started_at is None:
        raise HTTPException(status_code=409, detail="Brak aktywnej sesji MES.")
    reports = db.query(ServiceShiftReport).filter(
        ServiceShiftReport.operator_id == user["id"],
        ServiceShiftReport.report_date == started_at.date(),
    ).all()
    if not any(row.czy_zatwierdzony for row in reports):
        raise HTTPException(status_code=409, detail="Raport nie jest zatwierdzony.")
    for report in reports:
        report.czy_zatwierdzony = False
    db.commit()
    return current_shift(db, user, report_date)


@router.get("/", response_model=list[ReportRead], dependencies=[Depends(admin_required)])
def list_reports(
    db: db_dependency,
    report_date: date | None = None,
    mould_id: int | None = None,
    mould_number: str | None = None,
):
    query = db.query(ServiceShiftReport, Users.username).join(Users, Users.id == ServiceShiftReport.operator_id)
    if report_date is not None:
        query = query.filter(ServiceShiftReport.report_date == report_date)
    if mould_id is not None or mould_number:
        matching_reports = db.query(ServiceShiftReportMould.report_id)
        if mould_id is not None:
            matching_reports = matching_reports.filter(ServiceShiftReportMould.mould_id == mould_id)
        if mould_number:
            matching_reports = matching_reports.filter(func.upper(ServiceShiftReportMould.mould_number) == mould_number.strip().upper())
        query = query.filter(ServiceShiftReport.id.in_(matching_reports))
    rows = query.order_by(ServiceShiftReport.shift_started_at.desc(), ServiceShiftReport.id).all()
    return [report_payload(report, username) for report, username in rows]
