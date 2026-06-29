from __future__ import annotations

import pytest

from app.adapters.mes.api_client import MesApiClient, MesApiError, MesApiValidationError, encrypt_password, normalize_mes_api_base_url


def test_encrypt_password_matches_live_frontend_output() -> None:
    assert encrypt_password("12345678") == "VvYeB9ySsK3jxTaf6sHO9A=="


def test_normalize_mes_api_base_url_accepts_login_page_url() -> None:
    assert normalize_mes_api_base_url("http://192.168.2.43:3060/login") == "http://192.168.2.43:3060/api"


def test_normalize_mes_api_base_url_keeps_host_and_port() -> None:
    assert normalize_mes_api_base_url("http://192.168.2.43:3060/api") == "http://192.168.2.43:3060/api"


def test_parse_response_raises_validation_error_for_structured_mes_failures() -> None:
    client = MesApiClient(base_url="http://192.168.2.43:3060/login", username="MW", password="12345678")

    class FakeResponse:
        ok = True
        status_code = 200
        reason = "OK"
        text = '{"status":500,"message":"校验失败"}'
        headers = {"content-type": "application/json"}

        @staticmethod
        def json():
            return {
                "status": 500,
                "message": "校验失败",
                "data": [{"fullCellRef": "'订单表格'!E13", "message": "5'修饰类型不正确"}],
            }

    with pytest.raises(MesApiValidationError) as exc_info:
        client._parse_response(FakeResponse())

    assert exc_info.value.details == [{"fullCellRef": "'订单表格'!E13", "message": "5'修饰类型不正确"}]


def test_create_and_price_quote_order_tolerates_min_price_business_error(monkeypatch) -> None:
    client = MesApiClient(base_url="http://192.168.2.43:3060/login", username="MW", password="12345678")

    monkeypatch.setattr(
        client,
        "create_quote_order",
        lambda **kwargs: {"data": {"quoteOrderNumber": "YW1"}},
    )

    def fake_calc_quote_price_and_persist(**kwargs):
        raise MesApiError("200 OK: 价格不能小于单价总价")

    monkeypatch.setattr(client, "calc_quote_price_and_persist", fake_calc_quote_price_and_persist)

    result = client.create_and_price_quote_order(production_order_id=101, discount=1.0)

    assert result["created"]["data"]["quoteOrderNumber"] == "YW1"
    assert result["priced"] is None
    assert result["priced_error"] == "200 OK: 价格不能小于单价总价"


def test_create_and_price_quote_order_still_raises_for_other_pricing_errors(monkeypatch) -> None:
    client = MesApiClient(base_url="http://192.168.2.43:3060/login", username="MW", password="12345678")

    monkeypatch.setattr(
        client,
        "create_quote_order",
        lambda **kwargs: {"data": {"quoteOrderNumber": "YW1"}},
    )

    def fake_calc_quote_price_and_persist(**kwargs):
        raise MesApiError("200 OK: 报价单状态不正确")

    monkeypatch.setattr(client, "calc_quote_price_and_persist", fake_calc_quote_price_and_persist)

    with pytest.raises(MesApiError, match="报价单状态不正确"):
        client.create_and_price_quote_order(production_order_id=101, discount=1.0)
