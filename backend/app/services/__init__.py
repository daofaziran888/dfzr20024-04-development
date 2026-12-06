"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.book import BookService
from app.services.restore import RestoreService
from app.services.paper_test import PaperTestService
from app.services.scan_batch import ScanBatchService
from app.services.version_diff import VersionDiffService
from app.services.storage import StorageService
from app.services.lend import LendService
from app.services.expert import ExpertService
from app.services.damage import DamageService
from app.services.publish import PublishService
from app.services.catalog import CatalogService
from app.services.feedback import FeedbackService
from app.services.grant import GrantService
from app.services.exhibit import ExhibitService
from app.services.insurance import InsuranceService
from app.services.transcript import TranscriptService
from app.services.temp_monitor import TempMonitorService
from app.services.microfilm import MicrofilmService
from app.services.bind_repair import BindRepairService
from app.services.emergency import EmergencyService
from app.services.acid_disposal import AcidDisposalService

SERVICES: dict[str, BaseModuleService] = {
    "book": BookService(),
    "restore": RestoreService(),
    "paper_test": PaperTestService(),
    "scan_batch": ScanBatchService(),
    "version_diff": VersionDiffService(),
    "storage": StorageService(),
    "lend": LendService(),
    "expert": ExpertService(),
    "damage": DamageService(),
    "publish": PublishService(),
    "catalog": CatalogService(),
    "feedback": FeedbackService(),
    "grant": GrantService(),
    "exhibit": ExhibitService(),
    "insurance": InsuranceService(),
    "transcript": TranscriptService(),
    "temp_monitor": TempMonitorService(),
    "microfilm": MicrofilmService(),
    "bind_repair": BindRepairService(),
    "emergency": EmergencyService(),
    "acid_disposal": AcidDisposalService(),
}


# 酸化处置在界面与接口上可能使用不同 key，统一指向同一个领域服务与同一份单据。
ACID_ALIASES = ("acidification", "acid_treatment", "deacidification", "acid_order")
for _alias in ACID_ALIASES:
    SERVICES.setdefault(_alias, SERVICES["acid_disposal"])


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
