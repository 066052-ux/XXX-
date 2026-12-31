import pytest
from pydantic import ValidationError

from app.schemas import CustomerCreate, CustomerUpdate


@pytest.mark.parametrize("stage", [
    "new", "contacted", "qualified", "test_drive",
    "quoted", "negotiating", "won", "lost",
])
def test_customer_create_accepts_supported_sales_stages(stage):
    assert CustomerCreate(name="测试客户", stage=stage).stage == stage


@pytest.mark.parametrize("stage", ["unknown", "pending", "closed", ""])
def test_customer_create_rejects_unsupported_sales_stage(stage):
    with pytest.raises(ValidationError):
        CustomerCreate(name="测试客户", stage=stage)


@pytest.mark.parametrize("stage", ["unknown", "pending", "closed", ""])
def test_customer_update_rejects_unsupported_sales_stage(stage):
    with pytest.raises(ValidationError):
        CustomerUpdate(stage=stage)


def test_customer_update_allows_omitting_stage():
    assert CustomerUpdate(name="新名称").model_dump(exclude_unset=True) == {"name": "新名称"}
