"""Validate portable settings and map source strings before workbook validation."""
from typing import Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

from .browser import demo_config


class Source(BaseModel):
    name: str
    source: Literal["list", "detail"]
    selector: str
    attr: str = ""


class Rule(BaseModel):
    column: str
    source: str = ""
    fixed: str = ""
    default: str = ""
    type: Literal["text", "phone", "date", "time", "integer"] = "text"
    required: bool = False


class Config(BaseModel):
    url: str
    channel: Literal["chrome", "chromium"] = "chrome"
    row: str
    detail: str = ""
    next: str = ""
    wait_ms: int = Field(10000, ge=100, le=120000)
    delay_ms: int = Field(500, ge=0, le=60000)
    max_pages: int = Field(1, ge=1, le=500)
    max_rows: int = Field(0, ge=0, le=100000)
    fields: list[Source]
    sheet: str = ""
    header: int = Field(0, ge=0)
    key: str = ""
    rules: list[Rule] = Field(default_factory=list)
    minutes: Optional[float] = Field(None, ge=0, allow_inf_nan=False)

    @field_validator("url")
    @classmethod
    def check_url(cls, url):
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.username is not None or "\\" in url or any(c.isspace() for c in url)):
            raise ValueError("网址必须是无账号密码的 HTTP 或 HTTPS 地址。")
        return url


class Edited(BaseModel):
    values: dict[str, str]
    skip: bool = False


class Preview(BaseModel):
    id: str
    job: str
    config: Config
    rows: Optional[list[Edited]] = None


def defaults(url):
    cfg = demo_config()
    types = {"Booking Date": "date", "Pickup Date": "date", "Pickup Time": "time",
             "Passenger Count": "integer", "Contact Number": "phone"}
    rules = []
    for field in cfg["fields"]:
        name = field["name"]
        rules.append(Rule(column="Phone Number" if name == "Contact Number" else name,
                          source=name, type=types.get(name, "text"),
                          required=name in ("Booking ID", "Customer Name")))
    return Config(**cfg, url=url, rules=rules, key="Booking ID", sheet="Orders", header=3).model_dump()


def map_rows(records, rules):
    if not records:
        raise ValueError("请先完成采集。")
    if any(rule.source and rule.source not in records[0] for rule in rules):
        raise ValueError("映射包含本次采集没有的字段，请检查映射或重新采集。")
    result = []
    for record in records:
        values = {}
        for rule in rules:
            raw = record.get(rule.source, "") if rule.source else rule.fixed
            values[rule.column] = raw.strip() or rule.default.strip()
        result.append({"values": values, "skip": False})
    return result
