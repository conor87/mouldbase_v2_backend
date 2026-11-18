from sqlalchemy import Column, Date, DateTime, String, Text, func
from db.database import Base

class SystemSetting(Base):
    __tablename__ = "system_settings"

    key = Column(String(100), primary_key=True, index=True)
    value = Column(Text, nullable=False)


class ReportEmailDelivery(Base):
    __tablename__ = "report_email_send_slots"

    report_date = Column(Date, primary_key=True)
    send_slot = Column(String(10), primary_key=True)
    sent_at = Column(DateTime, nullable=False, server_default=func.now())
