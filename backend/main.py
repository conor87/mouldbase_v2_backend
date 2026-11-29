from fastapi import FastAPI, HTTPException, Depends
from typing import Annotated, List
import asyncio
from datetime import datetime, timedelta
from models.service import ServiceLog, ServiceWorkstation
from sqlalchemy.orm import Session
from sqlalchemy import text
from pydantic import BaseModel
from db.database import SessionLocal, engine
from models.user import Users
from db.database import Base
from fastapi.middleware.cors import CORSMiddleware
from schemas.orders_position import Orders_position_Base, Orders_position_Model
from routers.auth import router as auth_router
from fastapi.middleware.cors import CORSMiddleware
from routers.mould import router as mould_router
from routers.moulds_tpm import router as moulds_tpm_router
from routers.moulds_book import router as moulds_book_router
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from routers.changeovers import router as changeovers_router
from models.changeovers import Changeover  # ważne przed create_all
from routers.changeovers import router as changeovers_router
from routers.changeovers_log import router as changeovers_log_router
from routers.changeovers_sync import router as changeovers_sync_router
from models.calendar import CalendarEntry  # wa‘•ne przed create_all
from routers.calendar import router as calendar_router
from models.calendar_log import CalendarLog  # wa‘•ne przed create_all
from routers.calendar_log import router as calendar_log_router
from models.production import MachineGroup, MachineStatus, OrderType, ProductionOrder, ProductionTask, Workstation, Operation, OperationLog, MachineShiftReport
from routers.production import router as production_router
from routers.machine_shift_reports import router as machine_shift_reports_router
from routers.production_sync import router as production_sync_router
from routers.production_preparation import router as production_preparation_router
from models.service import ServiceShiftReport, ServiceShiftReportMould  # before create_all
from routers.service import router as service_router
from routers.service_shift_reports import router as service_shift_reports_router
from routers.current_sv import router as current_sv_router
from models.analytics import AnalyticaWorkers, AnalyticaMachines, AnalyticaService  # before create_all
from routers.analytics import router as analytics_router
from models.mes_session import MesSessionLog  # before create_all
from routers.mes_session import router as mes_session_router
from models.service_guide import ServiceGuide, ServiceGuideStep  # before create_all
from routers.service_guides import router as service_guides_router
from models.settings import SystemSetting, ReportEmailDelivery  # before create_all
from routers.settings import router as settings_router
from routers.report_email import router as report_email_router, report_email_scheduler
from routers.work_hours import router as work_hours_router
from license import license_middleware, router as license_router
#test

app = FastAPI()
app.middleware("http")(license_middleware)

Path("../media").mkdir(parents=True, exist_ok=True)
Path("../media/book").mkdir(parents=True, exist_ok=True)
Path("../media/tpm").mkdir(parents=True, exist_ok=True)
Path("../media/service_guides").mkdir(parents=True, exist_ok=True)

app.mount("/media", StaticFiles(directory="media"), name="media")

origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    # "http://localhost:8000",
    # "http://127.0.0.1:8000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "http://10.10.77.75:5173",
    "http://10.10.77.75:4173",
    "http://192.168.1.29:5173",
]

app.add_middleware(
    CORSMiddleware,
    # allow_origins=origins,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    )
       
Base.metadata.create_all(bind=engine)
with engine.begin() as conn:
    conn.execute(text("ALTER TABLE system_settings ALTER COLUMN value TYPE TEXT"))
    conn.execute(text("""DO $$ BEGIN
        IF to_regclass('public.report_email_deliveries') IS NOT NULL THEN
            INSERT INTO report_email_send_slots (report_date, send_slot, sent_at)
            SELECT report_date, 'first', sent_at FROM report_email_deliveries
            ON CONFLICT DO NOTHING;
        END IF;
    END $$"""))
    conn.execute(text("ALTER TABLE moulds ADD COLUMN IF NOT EXISTS storage_location TEXT"))
    conn.execute(text("ALTER TABLE service_guides ADD COLUMN IF NOT EXISTS mould_id INTEGER"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_service_guides_mould_id ON service_guides (mould_id)"))
    conn.execute(text("ALTER TABLE service_guide_steps ADD COLUMN IF NOT EXISTS extra_photo_1 TEXT"))
    conn.execute(text("ALTER TABLE service_guide_steps ADD COLUMN IF NOT EXISTS extra_photo_2 TEXT"))
    conn.execute(text("ALTER TABLE machine_shift_reports ADD COLUMN IF NOT EXISTS czy_zatwierdzony BOOLEAN NOT NULL DEFAULT FALSE"))
    conn.execute(text("ALTER TABLE machine_shift_reports ADD COLUMN IF NOT EXISTS workstation_names TEXT"))
    conn.execute(text("ALTER TABLE machine_shift_reports ADD COLUMN IF NOT EXISTS workstation_id INTEGER"))
    conn.execute(text("""
        UPDATE machine_shift_reports r SET workstation_id = w.id
        FROM workstations w
        WHERE r.workstation_id IS NULL AND r.workstation_names = w.name
    """))
    conn.execute(text("ALTER TABLE machine_shift_reports DROP CONSTRAINT IF EXISTS uq_machine_shift_report_order"))
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_machine_shift_report_order_workstation ON machine_shift_reports (operator_id, order_id, workstation_id, shift_started_at)"))
    conn.execute(text("""DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_machine_shift_reports_workstation_id') THEN
            ALTER TABLE machine_shift_reports ADD CONSTRAINT fk_machine_shift_reports_workstation_id
            FOREIGN KEY (workstation_id) REFERENCES workstations(id) ON DELETE SET NULL;
        END IF;
    END $$"""))
    conn.execute(text("ALTER TABLE service_log ADD COLUMN IF NOT EXISTS workstation_id INTEGER"))
    conn.execute(text("""
        INSERT INTO service_shift_report_moulds (report_id, mould_id, role, mould_number)
        SELECT r.id, m.id, 'serviced', COALESCE(m.mould_number, r.item_id)
        FROM service_shift_reports r
        LEFT JOIN moulds m ON UPPER(m.mould_number) = UPPER(r.item_id)
        WHERE r.item_type = 'service'
        ON CONFLICT (report_id, role) DO NOTHING
    """))
    conn.execute(text("""
        INSERT INTO service_shift_report_moulds (report_id, mould_id, role, mould_number)
        SELECT r.id, m.id, 'from', m.mould_number
        FROM service_shift_reports r
        JOIN changeovers c ON c.id = CASE WHEN r.item_id ~ '^[0-9]+$' THEN r.item_id::integer END
        JOIN moulds m ON m.id = c.from_mould_id
        WHERE r.item_type = 'changeover'
        ON CONFLICT (report_id, role) DO NOTHING
    """))
    conn.execute(text("""
        INSERT INTO service_shift_report_moulds (report_id, mould_id, role, mould_number)
        SELECT r.id, m.id, 'to', m.mould_number
        FROM service_shift_reports r
        JOIN changeovers c ON c.id = CASE WHEN r.item_id ~ '^[0-9]+$' THEN r.item_id::integer END
        JOIN moulds m ON m.id = c.to_mould_id
        WHERE r.item_type = 'changeover'
        ON CONFLICT (report_id, role) DO NOTHING
    """))
    conn.execute(text("""
        UPDATE service_shift_reports r
        SET title = 'Przezbrojenie #' || r.item_id
        WHERE r.item_type = 'changeover'
          AND r.title <> 'Przezbrojenie #' || r.item_id
          AND EXISTS (SELECT 1 FROM service_shift_report_moulds m WHERE m.report_id = r.id AND m.role = 'from')
          AND EXISTS (SELECT 1 FROM service_shift_report_moulds m WHERE m.report_id = r.id AND m.role = 'to')
    """))
    conn.execute(text("""
        UPDATE service_shift_reports r
        SET title = 'Serwis formy'
        WHERE r.item_type = 'service'
          AND r.title <> 'Serwis formy'
          AND EXISTS (SELECT 1 FROM service_shift_report_moulds m WHERE m.report_id = r.id AND m.role = 'serviced')
    """))

app.include_router(auth_router)
app.include_router(license_router)
app.include_router(mould_router)
app.include_router(moulds_tpm_router)
app.include_router(moulds_book_router)
app.include_router(changeovers_sync_router)
app.include_router(changeovers_router)
app.include_router(changeovers_log_router)
app.include_router(calendar_router)
app.include_router(calendar_log_router)
app.include_router(production_sync_router)
app.include_router(production_router)
app.include_router(machine_shift_reports_router)
app.include_router(production_preparation_router)
app.include_router(service_router)
app.include_router(service_shift_reports_router)
app.include_router(current_sv_router)
app.include_router(analytics_router)
app.include_router(mes_session_router)
app.include_router(service_guides_router)
app.include_router(settings_router)
app.include_router(report_email_router)
app.include_router(work_hours_router)

def auto_release_assigned_workstations(db: Session, released_at: datetime) -> tuple[int, int, int]:
    production_workstations = (
        db.query(Workstation)
        .filter(Workstation.user_id.isnot(None))
        .all()
    )
    service_workstations = (
        db.query(ServiceWorkstation)
        .filter(ServiceWorkstation.user_id.isnot(None))
        .all()
    )

    user_ids = {
        ws.user_id
        for ws in [*production_workstations, *service_workstations]
        if ws.user_id is not None
    }
    users = db.query(Users).filter(Users.id.in_(user_ids)).all() if user_ids else []
    usernames = {user.id: user.username for user in users}

    production_logs = 0
    for ws in production_workstations:
        if ws.current_operation_id:
            db.add(OperationLog(
                operation_id=ws.current_operation_id,
                status_id=ws.status_id,
                workstation_id=ws.id,
                user_id=ws.user_id,
                note="Wylogowanie",
                created_at=released_at,
            ))
            production_logs += 1

    service_logs = 0
    service_created_at = released_at.isoformat(timespec="seconds")
    for ws in service_workstations:
        username = usernames.get(ws.user_id, str(ws.user_id))
        db.add(ServiceLog(
            operator=username,
            created_at=service_created_at,
            status_service="Wylogowanie",
            mes_activ_service_id=ws.aktualne_zlecenie_serwisowe_id,
            mes_activ_changeover_id=ws.aktualne_przezbrojenie_id,
            status_changeover=None,
        ))
        service_logs += 1

    for user_id in user_ids:
        db.add(MesSessionLog(
            user_id=user_id,
            username=usernames.get(user_id, str(user_id)),
            action="logout",
            created_at=released_at,
        ))

    db.query(Workstation).update({
        Workstation.user_id: None,
        Workstation.status_id: None,
        Workstation.current_task_id: None,
        Workstation.current_operation_id: None
    })
    db.query(ServiceWorkstation).update({
        ServiceWorkstation.user_id: None,
        ServiceWorkstation.status_changeovers: None,
        ServiceWorkstation.st: None,
        ServiceWorkstation.aktualne_przezbrojenie_id: None,
        ServiceWorkstation.aktualne_zlecenie_serwisowe_id: None,
        ServiceWorkstation.aktualny_typ_zlecenia: None
    })

    return production_logs, service_logs, len(user_ids)


async def auto_release_workstations_daily():
    while True:
        now = datetime.now()
        target = now.replace(hour=23, minute=45, second=0, microsecond=0)
        if now >= target:
            target += timedelta(days=1)
        seconds_to_wait = (target - now).total_seconds()
        print(f"[Scheduler] Czekam {seconds_to_wait} sekund na zwolnienie stanowisk o 23:45")
        await asyncio.sleep(seconds_to_wait)
        
        print("[Scheduler] Rozpoczynam automatyczne zwalnianie stanowisk...")
        db = SessionLocal()
        try:
            # Sprawdzenie czy autowylogowanie jest włączone w bazie danych
            setting = db.query(SystemSetting).filter(SystemSetting.key == "auto_logout_enabled").first()
            enabled = setting.value == "true" if setting else True  # domyślnie True, jeśli wpis jeszcze nie istnieje

            if not enabled:
                print("[Scheduler] Automatyczne wylogowywanie jest obecnie WYŁĄCZONE. Pomijam zwolnienie stanowisk.")
            else:
                production_logs, service_logs, session_logs = auto_release_assigned_workstations(db, target)
                db.commit()
                print(
                    "[Scheduler] Wszystkie stanowiska zostaly pomyslnie zwolnione. "
                    f"Logi: produkcja={production_logs}, serwis={service_logs}, sesje={session_logs}."
                )
        except Exception as e:
            db.rollback()
            print(f"[Scheduler] Błąd podczas zwalniania stanowisk: {e}")
        finally:
            db.close()


@app.on_event("startup")
async def startup_event():
    asyncio.create_task(auto_release_workstations_daily())
    asyncio.create_task(report_email_scheduler())



if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
