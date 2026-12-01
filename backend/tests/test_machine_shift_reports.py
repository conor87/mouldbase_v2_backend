import unittest
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from db.database import Base
from models.production import (
    MachineShiftReport, MachineStatus, Operation, OperationLog, OrderType,
    ProductionOrder, ProductionTask, Workstation,
)
from models.user import Users
from routers.machine_shift_reports import (
    ReportChoice, confirm_current_report, current_shift, list_reports,
    save_current_choice,
)


class MachineShiftReportTests(unittest.TestCase):
    def test_same_order_can_be_reported_separately_for_two_machines(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        try:
            with Session(engine) as db:
                user = Users(username="operator")
                status = MachineStatus(status_no=1, name="Praca")
                order_type = OrderType(code="TEST", name="Test")
                machines = [Workstation(name="M1"), Workstation(name="M2")]
                db.add_all([user, status, order_type, *machines])
                db.flush()
                order = ProductionOrder(order_number="ORDER-1", order_type_id=order_type.id)
                db.add(order)
                db.flush()
                task = ProductionTask(order_id=order.id, detail_number="D", detail_name="Detail")
                db.add(task)
                db.flush()
                operation = Operation(task_id=task.id, operation_no=1, description="Production")
                db.add(operation)
                db.flush()
                db.add_all([
                    OperationLog(operation_id=operation.id, status_id=status.id,
                                 workstation_id=machine.id, user_id=user.id,
                                 created_at=datetime.now())
                    for machine in machines
                ])
                db.commit()

                identity = {"id": user.id, "username": user.username}
                day = datetime.now().date()
                shift = current_shift(db, identity, day)
                self.assertEqual({item.workstation_id for item in shift.orders},
                                 {machine.id for machine in machines})
                self.assertEqual([item.order_id for item in shift.orders], [order.id] * 2)

                save_current_choice(ReportChoice(order_id=order.id,
                                                 workstation_id=machines[0].id,
                                                 remaining_hours=2), db, identity, day)
                with self.assertRaises(HTTPException) as incomplete:
                    confirm_current_report(db, identity, day)
                self.assertEqual(incomplete.exception.status_code, 409)
                save_current_choice(ReportChoice(order_id=order.id,
                                                 workstation_id=machines[1].id,
                                                 remaining_hours=5), db, identity, day)
                confirm_current_report(db, identity, day)

                next_operator = Users(username="next_operator")
                db.add(next_operator)
                db.flush()
                db.add(OperationLog(operation_id=operation.id, status_id=status.id,
                                    workstation_id=machines[0].id, user_id=next_operator.id,
                                    created_at=datetime.now()))
                db.commit()
                next_identity = {"id": next_operator.id, "username": next_operator.username}
                self.assertEqual(len(current_shift(db, identity, day).orders), 2)
                self.assertEqual(len(current_shift(db, next_identity, day).orders), 1)
                save_current_choice(ReportChoice(order_id=order.id,
                                                 workstation_id=machines[0].id,
                                                 remaining_hours=4), db, next_identity, day)

                reports = db.query(MachineShiftReport).all()
                self.assertEqual(len(reports), 3)
                self.assertEqual({(report.operator_id, report.workstation_id): report.remaining_hours
                                  for report in reports},
                                 {(user.id, machines[0].id): 2,
                                  (user.id, machines[1].id): 5,
                                  (next_operator.id, machines[0].id): 4})
                self.assertTrue(all(report.czy_zatwierdzony for report in reports if report.operator_id == user.id))
                self.assertEqual(len(list_reports(db, day)), 3)
        finally:
            engine.dispose()
