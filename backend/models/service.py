from sqlalchemy import Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from db.database import Base


class ServiceWorkstation(Base):
    __tablename__ = "stanowiska_service"

    id = Column(Integer, primary_key=True, index=True)
    nazwa_stanowiska = Column(String(100), nullable=False, unique=True)
    st = Column(String(50), nullable=True)
    status = Column(String(50), nullable=True)
    aktualne_przezbrojenie_id = Column(Integer, nullable=True)
    aktualne_zlecenie_serwisowe_id = Column(Integer, nullable=True)
    aktualny_typ_zlecenia = Column(String(100), nullable=True)
    status_changeovers = Column(String(50), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ServiceLog(Base):
    __tablename__ = "service_log"

    id = Column(Integer, primary_key=True, index=True)
    operator = Column(String(100), nullable=True)
    created_at = Column(String(50), nullable=True)
    status_service = Column(String(50), nullable=True)
    mes_activ_service_id = Column(Integer, nullable=True)
    mes_activ_changeover_id = Column(Integer, nullable=True)
    status_changeover = Column(String(50), nullable=True)
    mould_number = Column(String(50), nullable=True)
    workstation_id = Column(Integer, ForeignKey("stanowiska_service.id", ondelete="SET NULL"), nullable=True)


class ServiceShiftReport(Base):
    __tablename__ = "service_shift_reports"
    __table_args__ = (
        UniqueConstraint("operator_id", "shift_started_at", "item_type", "item_id", name="uq_service_shift_report_item"),
        CheckConstraint("item_type IN ('changeover', 'service')", name="ck_service_shift_report_type"),
        CheckConstraint("remaining_hours BETWEEN 1 AND 8 OR remaining_hours IS NULL", name="ck_service_shift_report_hours"),
        CheckConstraint("is_completed OR remaining_hours IS NOT NULL", name="ck_service_shift_report_choice"),
        CheckConstraint("NOT is_completed OR remaining_hours IS NULL", name="ck_service_shift_report_completed"),
    )

    id = Column(Integer, primary_key=True)
    report_date = Column(Date, nullable=False, index=True)
    shift_started_at = Column(DateTime, nullable=False)
    operator_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    item_type = Column(String(20), nullable=False)
    item_id = Column(String(100), nullable=False)
    title = Column(Text, nullable=False)
    workstation_names = Column(Text, nullable=True)
    remaining_hours = Column(Integer, nullable=True)
    is_completed = Column(Boolean, nullable=False, default=False)
    czy_zatwierdzony = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    moulds = relationship("ServiceShiftReportMould", back_populates="report", cascade="all, delete-orphan")


class ServiceShiftReportMould(Base):
    __tablename__ = "service_shift_report_moulds"
    __table_args__ = (
        UniqueConstraint("report_id", "role", name="uq_service_shift_report_mould_role"),
        CheckConstraint("role IN ('from', 'to', 'serviced')", name="ck_service_shift_report_mould_role"),
    )

    id = Column(Integer, primary_key=True)
    report_id = Column(Integer, ForeignKey("service_shift_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    mould_id = Column(Integer, ForeignKey("moulds.id", ondelete="SET NULL"), nullable=True, index=True)
    role = Column(String(20), nullable=False)
    mould_number = Column(String(128), nullable=False)

    report = relationship("ServiceShiftReport", back_populates="moulds")
