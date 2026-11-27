from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class CalibrationRule(Base):
    """校准规则版本：每次更新追加新版本，旧版本保留供复现。"""

    __tablename__ = 'calibration_rules'
    __table_args__ = (UniqueConstraint('run_id', 'version'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'), index=True)
    version: Mapped[int]
    payload: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    created_at: Mapped[str] = mapped_column(String(32))


class CalibrationConclusion(Base):
    """按组出具的改判结论：规则更新后受影响组的当前结论失效重算，旧结论保留。"""

    __tablename__ = 'calibration_conclusions'

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'), index=True)
    group_code: Mapped[str] = mapped_column(String(8))
    rule_version: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), index=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    created_at: Mapped[str] = mapped_column(String(32))
