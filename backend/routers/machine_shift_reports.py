from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import or_

from db.database import db_dependency
from models.production import MachineShiftReport, MachineStatus, Operation, OperationLog, ProductionOrder, ProductionTask, Workstation
from models.user import Users
from routers.auth import admin_required, get_current_user

router = APIRouter(prefix="/machine-shift-reports", tags=["machine-shift-reports"])


class ReportChoice(BaseModel):
    order_id: int
    workstation_id: int
    remaining_hours: int | None = Field(default=None, ge=1, le=8)
    is_completed: bool = False

    @model_validator(mode="after")
    def one_choice(self):
        if self.is_completed == (self.remaining_hours is not None):
            raise ValueError("Wybierz 1–8 godzin albo zakończenie (+).")
        return self


class ShiftOrder(BaseModel):
    order_id: int
    workstation_id: int
    order_number: str
    team: str | None = None
    product_name: str | None = None
    workstation_names: str | None = None
    remaining_hours: int | None = None
    is_completed: bool = False
    czy_zatwierdzony: bool = False


class CurrentShift(BaseModel):
    shift_started_at: datetime | None
    orders: list[ShiftOrder]


class ReportRead(BaseModel):
    id: int
    report_date: date
    shift_started_at: datetime
    operator_id: int
    operator_name: str
    order_id: int
    workstation_id: int | None
    order_number: str
    team: str | None
    product_name: str | None
    workstation_names: str | None
    remaining_hours: int | None
    is_completed: bool
    czy_zatwierdzony: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


def active_shift_start(db, operator_id: int, report_date: date | None = None) -> datetime:
    # A daily report must survive logout and another login on the same day.
    day = report_date or date.today()
    if day > date.today():
        raise HTTPException(status_code=422, detail="Nie można sporządzić raportu z przyszłego dnia.")
    return datetime.combine(day, time.min)


def shift_orders(db, operator_id: int, started_at: datetime):
    return (
        db.query(ProductionOrder, Workstation)
        .join(ProductionTask, ProductionTask.order_id == ProductionOrder.id)
        .join(Operation, Operation.task_id == ProductionTask.id)
        .join(OperationLog, OperationLog.operation_id == Operation.id)
        .join(Workstation, Workstation.id == OperationLog.workstation_id)
        .join(MachineStatus, MachineStatus.id == OperationLog.status_id)
        .filter(
            OperationLog.user_id == operator_id,
            OperationLog.created_at >= started_at,
            OperationLog.created_at < started_at + timedelta(days=1),
            OperationLog.created_at <= datetime.now(),
            MachineStatus.status_no.in_([1, 2, 3]),
            or_(OperationLog.note.is_(None), OperationLog.note != "Wylogowanie"),
        )
        .distinct()
        .order_by(Workstation.name, ProductionOrder.order_number)
        .all()
    )


def workstation_names_by_order(db, operator_id: int, started_at: datetime, end_at: datetime | None = None):
    rows = (
        db.query(ProductionTask.order_id, Workstation.name)
        .join(Operation, Operation.task_id == ProductionTask.id)
        .join(OperationLog, OperationLog.operation_id == Operation.id)
        .join(Workstation, Workstation.id == OperationLog.workstation_id)
        .join(MachineStatus, MachineStatus.id == OperationLog.status_id)
        .filter(
            OperationLog.user_id == operator_id,
            OperationLog.created_at >= started_at,
            OperationLog.created_at < started_at + timedelta(days=1),
            OperationLog.created_at <= (end_at or datetime.now()),
            MachineStatus.status_no.in_([1, 2, 3]),
            or_(OperationLog.note.is_(None), OperationLog.note != "Wylogowanie"),
        )
        .distinct()
        .all()
    )
    names_by_order = {}
    for order_id, name in rows:
        names_by_order.setdefault(order_id, set()).add(name)
    return {order_id: ", ".join(sorted(names)) for order_id, names in names_by_order.items()}


def report_payload(report, operator_name, order, workstation_names=None):
    return ReportRead(
        id=report.id,
        report_date=report.report_date,
        shift_started_at=report.shift_started_at,
        operator_id=report.operator_id,
        operator_name=operator_name,
        order_id=report.order_id,
        workstation_id=report.workstation_id,
        order_number=order.order_number,
        team=order.team,
        product_name=order.product_name,
        workstation_names=workstation_names or report.workstation_names,
        remaining_hours=report.remaining_hours,
        is_completed=report.is_completed,
        czy_zatwierdzony=report.czy_zatwierdzony,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


@router.get("/current", response_model=CurrentShift)
def current_shift(db: db_dependency, user=Depends(get_current_user), report_date: date | None = Query(None)):
    operator_id = user["id"]
    started_at = active_shift_start(db, operator_id, report_date)
    if started_at is None:
        return CurrentShift(shift_started_at=None, orders=[])

    orders = shift_orders(db, operator_id, started_at)
    saved = {
        (row.order_id, row.workstation_id): row
        for row in db.query(MachineShiftReport).filter(
            MachineShiftReport.operator_id == operator_id,
            MachineShiftReport.report_date == started_at.date(),
        ).order_by(MachineShiftReport.shift_started_at).all()
    }
    return CurrentShift(
        shift_started_at=started_at,
        orders=[
            ShiftOrder(
                order_id=order.id,
                workstation_id=workstation.id,
                order_number=order.order_number,
                team=order.team,
                product_name=order.product_name,
                workstation_names=workstation.name,
                remaining_hours=saved[(order.id, workstation.id)].remaining_hours if (order.id, workstation.id) in saved else None,
                is_completed=saved[(order.id, workstation.id)].is_completed if (order.id, workstation.id) in saved else False,
                czy_zatwierdzony=saved[(order.id, workstation.id)].czy_zatwierdzony if (order.id, workstation.id) in saved else False,
            )
            for order, workstation in orders
        ],
    )


@router.put("/current", response_model=ReportRead)
def save_current_choice(payload: ReportChoice, db: db_dependency, user=Depends(get_current_user), report_date: date | None = Query(None)):
    operator_id = user["id"]
    started_at = active_shift_start(db, operator_id, report_date)
    if started_at is None:
        raise HTTPException(status_code=409, detail="Brak aktywnej sesji MES.")
    match = next(((order, workstation) for order, workstation in shift_orders(db, operator_id, started_at)
                  if order.id == payload.order_id and workstation.id == payload.workstation_id), None)
    if match is None:
        raise HTTPException(status_code=403, detail="Zlecenie i maszyna nie należą do czynności operatora z wybranego dnia.")
    order, workstation = match

    already_confirmed = db.query(MachineShiftReport.id).filter(
        MachineShiftReport.operator_id == operator_id,
        MachineShiftReport.report_date == started_at.date(),
        MachineShiftReport.czy_zatwierdzony.is_(True),
    ).first()
    if already_confirmed:
        raise HTTPException(status_code=409, detail="Raport został już zatwierdzony.")

    report = db.query(MachineShiftReport).filter(
        MachineShiftReport.operator_id == operator_id,
        MachineShiftReport.order_id == order.id,
        MachineShiftReport.workstation_id == workstation.id,
        MachineShiftReport.report_date == started_at.date(),
    ).order_by(MachineShiftReport.shift_started_at.desc()).first()
    if report is None:
        report = MachineShiftReport(
            report_date=started_at.date(),
            shift_started_at=started_at,
            operator_id=operator_id,
            order_id=order.id,
            workstation_id=workstation.id,
        )
        db.add(report)
    report.remaining_hours = payload.remaining_hours
    report.is_completed = payload.is_completed
    report.workstation_names = workstation.name
    db.commit()
    db.refresh(report)
    return report_payload(report, user["username"], order)


@router.post("/current/confirm", response_model=CurrentShift)
def confirm_current_report(db: db_dependency, user=Depends(get_current_user), report_date: date | None = Query(None)):
    operator_id = user["id"]
    started_at = active_shift_start(db, operator_id, report_date)
    if started_at is None:
        raise HTTPException(status_code=409, detail="Brak aktywnej sesji MES.")

    orders = shift_orders(db, operator_id, started_at)
    if not orders:
        raise HTTPException(status_code=409, detail="Brak zleceń do zatwierdzenia.")
    reports = db.query(MachineShiftReport).filter(
        MachineShiftReport.operator_id == operator_id,
        MachineShiftReport.report_date == started_at.date(),
    ).all()
    report_by_order = {(report.order_id, report.workstation_id): report for report in reports}
    if any((order.id, workstation.id) not in report_by_order for order, workstation in orders):
        raise HTTPException(status_code=409, detail="Wybierz deklarację dla każdego zlecenia na każdej maszynie.")

    for order, workstation in orders:
        report_by_order[(order.id, workstation.id)].czy_zatwierdzony = True
        report_by_order[(order.id, workstation.id)].workstation_names = workstation.name
    db.commit()
    return current_shift(db, user, report_date)


@router.post("/current/unconfirm", response_model=CurrentShift)
def unconfirm_current_report(db: db_dependency, user=Depends(get_current_user), report_date: date | None = Query(None)):
    operator_id = user["id"]
    started_at = active_shift_start(db, operator_id, report_date)
    if started_at is None:
        raise HTTPException(status_code=409, detail="Brak aktywnej sesji MES.")
    reports = db.query(MachineShiftReport).filter(
        MachineShiftReport.operator_id == operator_id,
        MachineShiftReport.report_date == started_at.date(),
    ).all()
    if not any(report.czy_zatwierdzony for report in reports):
        raise HTTPException(status_code=409, detail="Raport nie jest zatwierdzony.")
    for report in reports:
        report.czy_zatwierdzony = False
    db.commit()
    return current_shift(db, user, report_date)


@router.get("/", response_model=list[ReportRead], dependencies=[Depends(admin_required)])
def list_reports(db: db_dependency, report_date: date | None = Query(None)):
    query = (
        db.query(MachineShiftReport, Users.username, ProductionOrder)
        .join(Users, Users.id == MachineShiftReport.operator_id)
        .join(ProductionOrder, ProductionOrder.id == MachineShiftReport.order_id)
    )
    if report_date is not None:
        query = query.filter(MachineShiftReport.report_date == report_date)
    rows = query.order_by(
        MachineShiftReport.shift_started_at.desc(), MachineShiftReport.operator_id, ProductionOrder.order_number
    ).all()
    # Old reports could contain several machines in one text field. Once separate
    # machine reports exist, keep that legacy aggregate out of analytics and email.
    detailed_keys = {
        (report.operator_id, report.order_id, report.report_date)
        for report, _, _ in rows if report.workstation_id is not None
    }
    return [
        report_payload(
            report,
            username,
            order,
            workstation_names_by_order(db, report.operator_id, report.shift_started_at, report.updated_at).get(order.id)
            if not report.workstation_names else None,
        )
        for report, username, order in rows
        if report.workstation_id is not None
        or (report.operator_id, report.order_id, report.report_date) not in detailed_keys
    ]
