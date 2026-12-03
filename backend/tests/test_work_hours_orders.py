import unittest
from datetime import date
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from routers.work_hours import orders_by_workstation


class FakeDb:
    def execute(self, query, params):
        self.params = params
        self.sql = str(query.params(**params).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True,
        }))
        return self

    def mappings(self):
        return self

    def all(self):
        return [{"task": "Z-1", "hours": 3}, {"task": "Z-2", "hours": 2.5}]


class WorkHoursOrdersTests(unittest.TestCase):
    def test_multiple_workstations_are_filtered_and_aggregated(self):
        db = FakeDb()
        with patch("routers.work_hours.check_sources"):
            result = orders_by_workstation(
                workstation=["DMC805", "AG80L", "DMC805"],
                date_from=date(2026, 12, 1), date_to=date(2026, 12, 3), db=db,
            )
        self.assertEqual(db.params["workstations"], ["AG80L", "DMC805"])
        self.assertIn("'AG80L', 'DMC805'", db.sql)
        self.assertEqual(result["total_hours"], 5.5)
        self.assertEqual(result["workstation_count"], 2)

    def test_invalid_period_is_rejected(self):
        with self.assertRaises(HTTPException) as error:
            orders_by_workstation(
                workstation=["DMC805"], date_from=date(2026, 12, 3),
                date_to=date(2026, 12, 1), db=FakeDb(),
            )
        self.assertEqual(error.exception.status_code, 422)
