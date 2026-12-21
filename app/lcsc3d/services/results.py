"""Result record shared by component downloads and datasheet batches."""
from dataclasses import dataclass, field


@dataclass
class Result:
    part: str
    status: str
    title: str = ''
    model: str = ''
    message: str = ''
    files: list[str] = field(default_factory=list)
    folder: str = ''
    store_url: str = ''
    pending_formats: list[str] = field(default_factory=list)
    completed_formats: list[str] = field(default_factory=list)
    export_errors: list[str] = field(default_factory=list)
    model_diagnostics: list[dict] = field(default_factory=list)
    footprint_report: dict = field(default_factory=dict)
    brand: str = ''
    package: str = ''
    stock: object = ''
    price: object = ''
    currency_symbol: str = ''
    description: str = ''
    bom_file: str = ''
    pdf_status: str = ''
    pdf_report: str = ''
    pdf_model: str = ''