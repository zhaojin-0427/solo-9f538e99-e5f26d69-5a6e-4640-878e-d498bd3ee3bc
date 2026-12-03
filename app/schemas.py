"""请求 / 响应模型。位置一律整数毫米，区间 [start, end) 左闭右开。"""
from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class WeldCreate(BaseModel):
    length_mm: int = Field(..., gt=0, description="焊缝长度（毫米，正整数）")


class RepairCreate(BaseModel):
    start_mm: int = Field(..., ge=0, description="补焊起点（含），整数毫米")
    end_mm: int = Field(..., ge=1, description="补焊终点（不含），整数毫米")

    @model_validator(mode="after")
    def _check(self) -> "RepairCreate":
        if self.start_mm >= self.end_mm:
            raise ValueError("补焊区段必须满足 start_mm < end_mm（含起点不含终点）")
        return self


class OrderCreate(BaseModel):
    weld_id: int = Field(..., gt=0)
    start_mm: int = Field(..., ge=0, description="领单区段起点（含）")
    end_mm: int = Field(..., ge=1, description="领单区段终点（不含）")
    inspector: str = Field(..., min_length=1, max_length=64, description="探伤员标识")
    order_type: str = Field(
        default="original",
        pattern="^(original|reinspect)$",
        description="original=原扫查单（快照补焊段不计合格）；reinspect=补焊后复扫单（补焊段可验收入账）",
    )

    @model_validator(mode="after")
    def _check(self) -> "OrderCreate":
        if self.start_mm >= self.end_mm:
            raise ValueError("领单区段必须满足 start_mm < end_mm（含起点不含终点）")
        return self


class ReportCreate(BaseModel):
    order_id: int = Field(..., gt=0)
    start_mm: int = Field(..., ge=0, description="回报合格范围起点（含）")
    end_mm: int = Field(..., ge=1, description="回报合格范围终点（不含）")
    accept_partial: bool = Field(
        default=True,
        description="true=当场收下未失效的合格结果；false=整单退回并给出可拆单补报范围",
    )

    @model_validator(mode="after")
    def _check(self) -> "ReportCreate":
        if self.start_mm >= self.end_mm:
            raise ValueError("回报范围必须满足 start_mm < end_mm（含起点不含终点）")
        return self


class RangeOut(BaseModel):
    start_mm: int
    end_mm: int


def range_out(ranges: list[tuple[int, int]]) -> list[RangeOut]:
    return [RangeOut(start_mm=s, end_mm=e) for s, e in ranges]
