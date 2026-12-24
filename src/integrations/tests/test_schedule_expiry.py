"""A stalled worker must not leave a queue of repeated scheduled imports."""

from django.test import TestCase
from django_celery_beat.models import CrontabSchedule, IntervalSchedule, PeriodicTask


class ScheduleExpiryTests(TestCase):
    def interval(self, task, **kwargs):
        schedule, _ = IntervalSchedule.objects.get_or_create(
            every=15, period=IntervalSchedule.MINUTES
        )
        return PeriodicTask.objects.create(
            name=task, task=task, interval=schedule, **kwargs
        )

    def crontab(self, name, **fields):
        schedule, _ = CrontabSchedule.objects.get_or_create(**fields)
        return PeriodicTask.objects.create(
            name=name, task="Import from Trakt", crontab=schedule
        )

    def test_interval_import_expires_after_one_interval(self):
        task = self.interval("Import from YouTube History (Recurring)")
        self.assertEqual(task.expire_seconds, 15 * 60)

    def test_crontab_import_expires_after_its_period(self):
        daily = self.crontab("daily", minute="0", hour="4")
        two_hourly = self.crontab("two-hourly", minute="0", hour="*/2")
        quarter_hourly = self.crontab("quarter", minute="*/15", hour="*")
        self.assertEqual(daily.expire_seconds, 86400)
        self.assertEqual(two_hourly.expire_seconds, 7200)
        self.assertEqual(quarter_hourly.expire_seconds, 900)

    def test_numeric_crontab_fields_are_accepted(self):
        task = self.crontab("numbers", minute=30, hour=4)
        self.assertEqual(task.expire_seconds, 86400)

    def test_other_and_one_off_tasks_keep_no_expiry(self):
        self.assertIsNone(self.interval("Scheduled backup export").expire_seconds)
        self.assertIsNone(
            self.interval("Import from Trakt", one_off=True).expire_seconds
        )
