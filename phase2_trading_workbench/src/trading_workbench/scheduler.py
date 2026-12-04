"""Background task scheduling for strategy cycles."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from apscheduler.schedulers.background import BackgroundScheduler

from trading_workbench.application import PersistentWorkbench


class TradingScheduler:
    def __init__(self, workbench: PersistentWorkbench) -> None:
        self.workbench = workbench
        self.scheduler = BackgroundScheduler(timezone="Asia/Shanghai")

    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def add_interval_job(
        self,
        job_id: str,
        strategy_id: str,
        symbols: Sequence[str],
        interval_seconds: int,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        symbols = tuple(symbols)
        self.workbench.store.upsert_scheduled_job(
            job_id, strategy_id, symbols,
            interval_seconds=interval_seconds,
        )
        self.scheduler.add_job(
            self._run_job,
            "interval",
            seconds=interval_seconds,
            id=job_id,
            args=[job_id, strategy_id, symbols],
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )

    def add_cron_job(
        self,
        job_id: str,
        strategy_id: str,
        symbols: Sequence[str],
        cron: str,
    ) -> None:
        if not cron.strip():
            raise ValueError("cron must be non-empty")
        symbols = tuple(symbols)
        self.workbench.store.upsert_scheduled_job(
            job_id, strategy_id, symbols, cron=cron,
        )
        fields = cron.split()
        if len(fields) != 5:
            raise ValueError("cron must contain five fields: minute hour day month day_of_week")
        minute, hour, day, month, day_of_week = fields
        self.scheduler.add_job(
            self._run_job,
            "cron",
            minute=minute,
            hour=hour,
            day=day,
            month=month,
            day_of_week=day_of_week,
            id=job_id,
            args=[job_id, strategy_id, symbols],
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )

    def pause(self, job_id: str) -> None:
        self.scheduler.pause_job(job_id)

    def resume(self, job_id: str) -> None:
        self.scheduler.resume_job(job_id)

    def cancel(self, job_id: str) -> None:
        self.scheduler.remove_job(job_id)

    def run_now(self, job_id: str) -> object:
        job = self.scheduler.get_job(job_id)
        if job is None:
            raise KeyError(f"unknown scheduled job: {job_id}")
        return job.func(*job.args)

    def _run_job(
        self,
        job_id: str,
        strategy_id: str,
        symbols: Sequence[str],
    ) -> object:
        if strategy_id != self.workbench.strategy_id:
            raise ValueError("scheduled job strategy_id does not match workbench strategy")
        return self.workbench.run_cycle(tuple(symbols))
