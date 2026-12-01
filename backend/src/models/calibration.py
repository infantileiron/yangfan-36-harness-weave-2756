from datetime import datetime

from sqlalchemy import JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


class Calibration(Base):
    """织台校表：张力计与开口尺的零点偏差范围，同织台样片共用一组。"""

    __tablename__ = "calibrations"
    __table_args__ = (UniqueConstraint("loom", name="one_calibration_per_loom"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    loom: Mapped[str] = mapped_column(String(20), index=True)
    # 偏差范围以 min/max 两个端点记录，四个角点覆盖全部取值组合
    ranges: Mapped[dict] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(default=1)
    updated_by: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
