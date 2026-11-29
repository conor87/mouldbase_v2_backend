"""Daily operator reports by email; SMTP password is encrypted at rest."""

import asyncio
import html
import logging
import os
import re
import smtplib
import time
from datetime import date, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import text

from db.database import SessionLocal, db_dependency
from models.settings import ReportEmailDelivery, SystemSetting
from routers.auth import admin_required, superadmin_required
from routers.machine_shift_reports import list_reports as machine_reports
from routers.service_shift_reports import list_reports as service_reports

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/report-email", tags=["report-email"])
ADDRESS = re.compile(r"^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$")


class EmailSettings(BaseModel):
    recipients: list[str]
    sender: str = ""
    send_time_1: str
    send_time_2: str = ""
    host: str = ""
    port: int = Field(default=587, ge=1, le=65535)
    username: str = ""
    security: Literal["none", "starttls", "ssl"] = "starttls"
    has_password: bool = False

    @field_validator("recipients")
    @classmethod
    def valid_recipients(cls, values):
        cleaned = list(dict.fromkeys(value.strip() for value in values if value.strip()))
        if len(cleaned) > 50 or any(not ADDRESS.fullmatch(value) for value in cleaned):
            raise ValueError("Podaj maksymalnie 50 poprawnych adresów email.")
        return cleaned

    @field_validator("sender")
    @classmethod
    def valid_sender(cls, value):
        value = value.strip()
        if value and not ADDRESS.fullmatch(value):
            raise ValueError("Podaj poprawny adres nadawcy.")
        return value

    @field_validator("send_time_1", "send_time_2")
    @classmethod
    def valid_time(cls, value):
        if not value:
            return value
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
            raise ValueError("Godzina musi mieć format HH:MM.")
        return value

    @model_validator(mode="after")
    def different_times(self):
        if self.send_time_2 and self.send_time_1 == self.send_time_2:
            raise ValueError("Podaj dwie różne godziny wysyłki.")
        return self


class EmailSettingsUpdate(EmailSettings):
    password: str | None = None
    clear_password: bool = False


def _value(db, key, default=""):
    row = db.get(SystemSetting, key)
    return row.value if row else default


def _settings(db):
    security_default = "ssl" if os.getenv("SMTP_SSL") == "1" else (
        "starttls" if os.getenv("SMTP_STARTTLS", "1") == "1" else "none"
    )
    stored_password = _value(db, "report_email_password")
    return EmailSettings(
        recipients=[value for value in _value(db, "report_email_recipients").split(",") if value],
        sender=_value(db, "report_email_sender", os.getenv("SMTP_FROM", "")),
        send_time_1=_value(db, "report_email_send_time_1", _value(db, "report_email_send_time", "23:50")),
        send_time_2=_value(db, "report_email_send_time_2"),
        host=_value(db, "report_email_host", os.getenv("SMTP_HOST", "")),
        port=int(_value(db, "report_email_port", os.getenv("SMTP_PORT", "587"))),
        username=_value(db, "report_email_username", os.getenv("SMTP_USER", "")),
        security=_value(db, "report_email_security", security_default),
        has_password=bool(stored_password not in ("", "!") or (not stored_password and os.getenv("SMTP_PASSWORD"))),
    )


KEY_FILE = Path(__file__).resolve().parents[1] / ".report_email.key"


def _cipher(*, create=False):
    key = os.getenv("REPORT_EMAIL_ENCRYPTION_KEY")
    if not key:
        if create and not KEY_FILE.exists():
            try:
                fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            except OSError as exc:
                raise ValueError("Nie można utworzyć klucza hasła SMTP. Sprawdź uprawnienia katalogu backend.") from exc
            else:
                with os.fdopen(fd, "wb") as file:
                    file.write(Fernet.generate_key())
                    file.flush()
                    os.fsync(file.fileno())
        for _ in range(10):
            try:
                key = KEY_FILE.read_text(encoding="ascii").strip()
            except FileNotFoundError:
                break
            if key:
                break
            time.sleep(0.1)
        if not key:
            raise ValueError("Brak klucza hasła SMTP. Przywróć plik .report_email.key lub REPORT_EMAIL_ENCRYPTION_KEY.")
    return Fernet(key.encode("ascii"))


def _password(db):
    encrypted = _value(db, "report_email_password")
    if encrypted == "!":
        return ""
    if not encrypted:
        return os.getenv("SMTP_PASSWORD", "")
    try:
        return _cipher().decrypt(encrypted.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise ValueError("Nie można odszyfrować hasła SMTP. Sprawdź klucz szyfrowania.") from exc


@router.get("/settings", response_model=EmailSettings, dependencies=[Depends(superadmin_required)])
def get_email_settings(db: db_dependency):
    return _settings(db)


@router.put("/settings", response_model=EmailSettings, dependencies=[Depends(superadmin_required)])
def put_email_settings(payload: EmailSettingsUpdate, db: db_dependency):
    if payload.password and payload.clear_password:
        raise HTTPException(422, "Nie można jednocześnie podać i usunąć hasła.")
    for key, value in (
        ("report_email_recipients", ",".join(payload.recipients)),
        ("report_email_sender", payload.sender),
        ("report_email_send_time_1", payload.send_time_1),
        ("report_email_send_time_2", payload.send_time_2),
        ("report_email_host", payload.host.strip()),
        ("report_email_port", str(payload.port)),
        ("report_email_username", payload.username.strip()),
        ("report_email_security", payload.security),
    ):
        row = db.get(SystemSetting, key)
        if row is None:
            db.add(SystemSetting(key=key, value=value))
        else:
            row.value = value
    password_row = db.get(SystemSetting, "report_email_password")
    if payload.clear_password:
        if password_row:
            password_row.value = "!"
        else:
            db.add(SystemSetting(key="report_email_password", value="!"))
    elif payload.password:
        try:
            encrypted = _cipher(create=True).encrypt(payload.password.encode("utf-8")).decode("ascii")
        except (ValueError, TypeError) as exc:
            raise HTTPException(503, str(exc)) from exc
        if password_row:
            password_row.value = encrypted
        else:
            db.add(SystemSetting(key="report_email_password", value=encrypted))
    db.commit()
    return _settings(db)


def _line(*parts):
    return " | ".join(str(part) if part not in (None, "") else "—" for part in parts)


def _cell(value):
    return html.escape(str(value) if value not in (None, "") else "—", quote=True)


def _table(title, headers, rows):
    head = "".join(
        f'<th scope="col" style="padding:10px 12px;text-align:left;background:#1e3a5f;color:#ffffff;'
        f'font-size:12px;font-weight:600;border-bottom:1px solid #cbd5e1">{_cell(header)}</th>'
        for header in headers
    )
    body = "".join(
        '<tr>' + "".join(
            f'<td style="padding:10px 12px;vertical-align:top;border-bottom:1px solid #e2e8f0;'
            f'background:{"#f8fafc" if index % 2 else "#ffffff"};color:#1e293b;'
            f'font-size:13px;line-height:1.4;overflow-wrap:anywhere">{_cell(value)}</td>'
            for value in row
        ) + '</tr>'
        for index, row in enumerate(rows)
    ) or f'<tr><td colspan="{len(headers)}" style="padding:16px;color:#64748b;font-size:13px">Brak wpisów</td></tr>'
    return (
        f'<h2 style="margin:28px 0 10px;color:#0f172a;font-size:18px">{_cell(title)} '
        f'<span style="color:#64748b;font-size:14px">({len(rows)})</span></h2>'
        f'<table role="table" width="100%" cellpadding="0" cellspacing="0" '
        f'style="width:100%;border-collapse:collapse;border:1px solid #cbd5e1;border-radius:8px">'
        f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'
    )


def _message_body(db, report_date):
    production = sorted(
        machine_reports(db, report_date),
        key=lambda row: ((row.workstation_names or "").casefold(), row.order_number.casefold(), row.operator_name.casefold()),
    )
    service = sorted(
        service_reports(db, report_date=report_date),
        key=lambda row: (row.operator_name.casefold(), (row.workstation_names or "").casefold(), row.item_type, row.item_id),
    )
    lines = [f"Raporty operatorów z dnia {report_date:%d.%m.%Y}", ""]
    lines.extend([f"Maszyny ({len(production)}):", "Operator | Zlecenie | Zespół | Stanowisko | Wyrób | Deklaracja | Zatwierdzony"])
    for row in production:
        lines.append(_line(row.operator_name, row.order_number, row.team, row.workstation_names,
                           row.product_name, "+ Wykona" if row.is_completed else f"{row.remaining_hours} godz.",
                           "Tak" if row.czy_zatwierdzony else "Nie"))
    lines.extend(["", f"Serwis ({len(service)}):",
                  "Operator | Rodzaj | Zlecenie | Z formy | Na formę | Forma serwisowana | Stanowisko | Deklaracja | Zatwierdzony"])
    for row in service:
        moulds = {m.role: m.mould_number for m in row.moulds}
        lines.append(_line(row.operator_name, "Przezbrojenie" if row.item_type == "changeover" else "Serwis",
                           row.title, moulds.get("from"), moulds.get("to"), moulds.get("serviced"),
                           row.workstation_names, "+ Wykona" if row.is_completed else f"{row.remaining_hours} godz.",
                           "Tak" if row.czy_zatwierdzony else "Nie"))
    production_rows = [
        (row.operator_name, row.order_number, row.team, row.workstation_names, row.product_name,
         "+ Wykona" if row.is_completed else f"{row.remaining_hours} godz.",
         "Tak" if row.czy_zatwierdzony else "Nie")
        for row in production
    ]
    service_rows = []
    for row in service:
        moulds = {m.role: m.mould_number for m in row.moulds}
        declaration = "+ Wykona" if row.is_completed else f"{row.remaining_hours} godz."
        approved = "Tak" if row.czy_zatwierdzony else "Nie"
        service_rows.append((
            row.operator_name,
            "Przezbrojenie" if row.item_type == "changeover" else "Serwisowanie",
            row.title,
            moulds.get("from"), moulds.get("to"), moulds.get("serviced"),
            row.workstation_names, declaration, approved,
        ))
    html_body = (
        '<!doctype html><html lang="pl"><body style="margin:0;padding:24px;background:#f1f5f9;'
        'font-family:Arial,Helvetica,sans-serif">'
        '<div style="max-width:1050px;margin:0 auto;padding:24px;background:#ffffff;border-radius:12px">'
        '<div style="padding:20px 24px;background:#0f2744;border-radius:8px">'
        '<p style="margin:0 0 6px;color:#7dd3fc;font-size:13px;font-weight:bold">MOULDBOOK 2.0 · MES</p>'
        '<h1 style="margin:0;color:#ffffff;font-size:24px">Raporty operatorów</h1>'
        f'<p style="margin:8px 0 0;color:#cbd5e1;font-size:15px">{report_date:%d.%m.%Y} · '
        f'{len(production) + len(service)} pozycji</p></div>'
        + _table("Maszyny", ("Operator", "Zlecenie", "Zespół", "Stanowisko", "Wyrób", "Deklaracja", "Zatwierdzony"), production_rows)
        + _table("Serwis", ("Operator", "Rodzaj", "Zlecenie", "Z formy", "Na formę", "Forma serwisowana", "Stanowisko", "Deklaracja", "Zatwierdzony"), service_rows)
        + '<p style="margin:28px 0 0;color:#64748b;font-size:12px">Wiadomość wygenerowana automatycznie przez MouldBook 2.0.</p>'
        '</div></body></html>'
    )
    return "\n".join(lines), html_body, len(production) + len(service)


def _send(report_date, *, automatic=False, send_slot=None):
    with SessionLocal() as db:
        settings = _settings(db)
        if not settings.recipients:
            if automatic:
                return None
            raise ValueError("Skonfiguruj odbiorców w MES → Settings.")
        if not settings.host or not settings.sender:
            raise ValueError("Ustaw serwer SMTP i adres nadawcy w MES → Settings.")
        locked = db.execute(text("SELECT pg_try_advisory_xact_lock(894021, :day)"),
                            {"day": report_date.toordinal()}).scalar()
        if not locked:
            if automatic:
                return None
            raise ValueError("Raport z tego dnia jest już wysyłany.")
        existing_delivery = db.get(ReportEmailDelivery, (report_date, send_slot)) if automatic else None
        if automatic and existing_delivery:
            return None
        body, html_body, count = _message_body(db, report_date)
        msg = EmailMessage()
        msg["Subject"] = f"Raporty operatorów — {report_date:%d.%m.%Y}"
        msg["From"] = settings.sender
        msg["To"] = ", ".join(settings.recipients)
        msg.set_content(body)
        msg.add_alternative(html_body, subtype="html")
        timeout = 20
        smtp_type = smtplib.SMTP_SSL if settings.security == "ssl" else smtplib.SMTP
        with smtp_type(settings.host, settings.port, timeout=timeout) as smtp:
            if settings.security == "starttls":
                smtp.starttls()
            if settings.username:
                smtp.login(settings.username, _password(db))
            smtp.send_message(msg)
        if automatic:
            db.add(ReportEmailDelivery(report_date=report_date, send_slot=send_slot))
        db.commit()
        return {"report_date": report_date.isoformat(), "reports": count, "recipients": len(settings.recipients)}


class SendRequest(BaseModel):
    report_date: date


@router.post("/send", dependencies=[Depends(admin_required)])
def send_report(payload: SendRequest):
    try:
        return _send(payload.report_date)
    except (ValueError, smtplib.SMTPException, OSError) as exc:
        logger.exception("Nie udało się wysłać raportu email")
        raise HTTPException(502, f"Nie udało się wysłać raportu: {exc}") from exc


async def report_email_scheduler():
    while True:
        try:
            now = datetime.now()
            with SessionLocal() as db:
                settings = _settings(db)
            if settings.recipients:
                for slot, send_time in (("first", settings.send_time_1), ("second", settings.send_time_2)):
                    if send_time and now.strftime("%H:%M") >= send_time:
                        await asyncio.to_thread(_send, now.date(), automatic=True, send_slot=slot)
        except Exception:
            logger.exception("Automatyczna wysyłka raportów nie powiodła się")
        await asyncio.sleep(60)
