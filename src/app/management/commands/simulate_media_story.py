"""Export, replay and inspect Your Media Story scoring inputs.

The live path reads the user's cached Statistics day payloads once (read-only
unless ``--build-missing`` is asked for) and exports a portable snapshot. The
replay path needs no user or production database and runs the same production
scoring and selection functions on that snapshot. Diagnostics are printed only
by these development commands, never through Statistics responses.
"""

import json
from datetime import date
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from app import statistics_cache
from app.statistics_aggregator import collect_media_story_collector
from app.statistics_trends import (
    TREND_CONFIG,
    _merge_config,
    export_media_story_snapshot,
    replay_media_story_snapshot,
)

MAX_CANDIDATES = 200


def build_story_report(
    story,
    scope,
    candidates,
    *,
    missing_days=None,
    source=None,
):
    """Shape a diagnostic report from a story that carries diagnostics."""
    by_scope = story.get("byScope") or {}
    if not by_scope and scope == "all":
        by_scope = {"all": []}
    if scope not in by_scope:
        available = ", ".join(sorted(by_scope))
        msg = f"Scope '{scope}' is not present in this story (available: {available})."
        raise CommandError(msg)
    diagnostics = story.get("diagnostics") or {}
    selected = diagnostics.get("selectedByScope", {}).get(scope)
    if selected is None:
        selected = [
            {
                "periodIndex": obs.get("periodIndex"),
                "periodId": obs.get("periodId"),
                "periodLabel": obs.get("periodLabel"),
                "empty": obs.get("empty"),
                "headline": obs.get("headline"),
                "subtitle": obs.get("subtitle"),
                "cardTitle": obs.get("cardTitle"),
                "cardSubtitle": obs.get("cardSubtitle"),
            }
            for obs in by_scope.get(scope) or []
        ]
    periods = []
    for period in diagnostics.get("periods") or []:
        rows = period.get("candidates") or []
        if scope != "all":
            rows = [row for row in rows if row.get("mediaTypes") == [scope]]
        periods.append({**period, "candidates": rows[:candidates]})
    report = {
        "scope": scope,
        "availableScopes": sorted(by_scope.keys()),
        "granularity": story.get("granularity"),
        "periods": story.get("periods") or [],
        "selected": selected,
        "diagnostics": {
            "candidatesPerPeriod": candidates,
            "periods": periods,
        },
    }
    if source:
        report["source"] = source
    if missing_days is not None:
        report["missingDays"] = len(missing_days)
        if missing_days:
            report["missingDayExamples"] = [
                day.isoformat() for day in missing_days[:10]
            ]
    return report


class Command(BaseCommand):
    """Export a media-story scoring snapshot or replay one offline."""

    help = (
        "Export Your Media Story scoring inputs, or replay a portable "
        "snapshot without a production database. Read-only apart from "
        "optional day-cache builds."
    )
    requires_system_checks = []

    def add_arguments(self, parser):
        """Accept live-export, offline-replay and calibration options."""
        parser.add_argument("--user-id", type=int)
        parser.add_argument("--year", type=int)
        parser.add_argument("--range-name", default=None)
        parser.add_argument("--start-date", default=None)
        parser.add_argument("--end-date", default=None)
        parser.add_argument("--scope", default="all")
        parser.add_argument("--candidates", type=int, default=50)
        parser.add_argument("--format", choices=("json", "text"), default="json")
        parser.add_argument(
            "--export",
            default=None,
            help="Write the portable snapshot JSON here.",
        )
        parser.add_argument(
            "--replay",
            default=None,
            help="Replay an exported snapshot JSON.",
        )
        parser.add_argument(
            "--config",
            default=None,
            help="JSON scoring-config overrides.",
        )
        parser.add_argument(
            "--config-file",
            default=None,
            help="File of scoring-config overrides.",
        )
        parser.add_argument(
            "--build-missing",
            action="store_true",
            help="Build missing day-cache payloads during live export.",
        )

    def _config_overrides(self, options):
        overrides = {}
        if options.get("config_file"):
            try:
                with Path(options["config_file"]).open(encoding="utf-8") as handle:
                    loaded = json.load(handle)
            except (OSError, ValueError) as exc:
                msg = f"Could not read config file: {exc}"
                raise CommandError(msg) from exc
            if not isinstance(loaded, dict):
                msg = "Config file must contain a JSON object."
                raise CommandError(msg)
            overrides.update(loaded)
        if options.get("config"):
            try:
                loaded = json.loads(options["config"])
            except ValueError as exc:
                msg = f"Invalid --config JSON: {exc}"
                raise CommandError(msg) from exc
            if not isinstance(loaded, dict):
                msg = "--config must be a JSON object."
                raise CommandError(msg)
            overrides.update(loaded)
        unknown = set(overrides) - set(TREND_CONFIG)
        if unknown:
            msg = f"Unknown scoring config keys: {', '.join(sorted(unknown))}"
            raise CommandError(msg)
        return overrides

    def _write_report(self, report, output_format):
        if output_format == "text":
            lines = [
                f"Scope: {report['scope']} ({report['granularity']})",
            ]
            for row in report.get("selected") or []:
                if row.get("empty"):
                    lines.append(f"{row.get('periodLabel')}: {row.get('headline')}")
                else:
                    card = " · ".join(
                        part
                        for part in (row.get("cardTitle"), row.get("cardSubtitle"))
                        if part
                    )
                    lines.append(
                        f"{row.get('periodLabel')}: {row.get('headline')} | "
                        f"{row.get('subtitle')} [{card}]"
                    )
            self.stdout.write("\n".join(lines))
            return
        self.stdout.write(json.dumps(report, indent=2, default=str))

    def _resolve_dates_and_days(self, user, options):
        today = timezone.localdate()
        if options.get("year"):
            year = options["year"]
            start_day = date(year, 1, 1)
            end_day = date(year, 12, 31)
            if year == today.year:
                end_day = min(end_day, today)
            return (
                start_day,
                end_day,
                statistics_cache._resolve_day_list(user, start_day, end_day),
            )
        if options.get("start_date") or options.get("end_date"):
            if not options.get("start_date") or not options.get("end_date"):
                msg = "Both --start-date and --end-date are required."
                raise CommandError(msg)
            try:
                start_date = date.fromisoformat(options["start_date"])
                end_date = date.fromisoformat(options["end_date"])
            except ValueError as exc:
                msg = "Dates must use YYYY-MM-DD."
                raise CommandError(msg) from exc
            return (
                start_date,
                end_date,
                statistics_cache._resolve_day_list(user, start_date, end_date),
            )
        range_name = options.get("range_name")
        if range_name not in statistics_cache.PREDEFINED_RANGES:
            range_name = getattr(user, "statistics_default_range", None)
        if range_name not in statistics_cache.PREDEFINED_RANGES:
            range_name = "Last 12 Months"
        start_date, end_date = statistics_cache._get_predefined_range_dates(range_name)
        day_list = statistics_cache._resolve_day_list(user, start_date, end_date)
        return start_date, end_date, day_list

    def handle(self, *args, **options):
        """Export a live snapshot or replay an exported one."""
        candidates = int(options["candidates"])
        if candidates < 1 or candidates > MAX_CANDIDATES:
            msg = f"--candidates must be between 1 and {MAX_CANDIDATES}."
            raise CommandError(msg)
        overrides = self._config_overrides(options)
        if options.get("replay"):
            if options.get("export"):
                msg = "--export cannot be combined with --replay."
                raise CommandError(msg)
            snapshot_path = Path(options["replay"])
            if not snapshot_path.is_file():
                msg = f"No snapshot file at {options['replay']}."
                raise CommandError(msg)
            try:
                with snapshot_path.open(encoding="utf-8") as handle:
                    snapshot = json.load(handle)
            except (OSError, ValueError) as exc:
                msg = f"Could not read snapshot: {exc}"
                raise CommandError(msg) from exc
            report_overrides = {
                **overrides,
                "diagnostic_candidates_per_period": candidates,
            }
            try:
                story = replay_media_story_snapshot(
                    snapshot,
                    config_overrides=report_overrides,
                    diagnostics=True,
                )
            except ValueError as exc:
                msg = str(exc)
                raise CommandError(msg) from exc
            report = build_story_report(
                story,
                options["scope"],
                candidates,
                source={"replay": options["replay"]},
            )
            self._write_report(report, options["format"])
            return

        if not options.get("user_id"):
            msg = "Pass --user-id for a live export or --replay for a snapshot."
            raise CommandError(msg)
        user_model = get_user_model()
        try:
            user = user_model.objects.get(id=options["user_id"])
        except user_model.DoesNotExist as exc:
            msg = f"No user with id {options['user_id']}."
            raise CommandError(msg) from exc
        start_date, end_date, day_list = self._resolve_dates_and_days(user, options)
        collector, missing_days = collect_media_story_collector(
            user,
            day_list,
            start_date,
            end_date,
            build_missing=bool(options["build_missing"]),
            missing_days=[],
        )
        scoring_config = _merge_config(overrides)
        snapshot = export_media_story_snapshot(
            user,
            collector,
            config=scoring_config,
        )
        if options.get("export"):
            export_path = Path(options["export"]).resolve()
            export_path.parent.mkdir(parents=True, exist_ok=True)
            with export_path.open("w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, indent=2, sort_keys=True)
                handle.write("\n")
            self.stderr.write(f"Wrote scoring snapshot to {export_path}")
        report_overrides = {
            **overrides,
            "diagnostic_candidates_per_period": candidates,
        }
        story = replay_media_story_snapshot(
            snapshot,
            config_overrides=report_overrides,
            diagnostics=True,
        )
        report = build_story_report(
            story,
            options["scope"],
            candidates,
            missing_days=missing_days,
            source={"user_id": user.id},
        )
        self._write_report(report, options["format"])
