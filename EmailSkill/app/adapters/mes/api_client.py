from __future__ import annotations

import json
import mimetypes
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import unquote, urlparse

import requests


AES_KEY = "0123456789abcdef"
AES_IV = "abcdef0123456789"


class MesApiError(RuntimeError):
    """Raised when the MES HTTP API returns an error response."""


class MesApiValidationError(MesApiError):
    """Raised when the MES API returns structured cell-level validation errors."""

    def __init__(self, message: str, details: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.details = details


@dataclass(frozen=True)
class MesToken:
    token_name: str
    token_value: str


def normalize_mes_api_base_url(base_url: str) -> str:
    value = (base_url or "").strip()
    if not value:
        raise ValueError("MES base URL cannot be empty")

    parsed = urlparse(value if "://" in value else f"http://{value}")
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"Invalid MES base URL: {base_url}")
    return f"{parsed.scheme}://{parsed.netloc}/api"


def encrypt_password(password: str) -> str:
    if password is None:
        raise ValueError("MES password cannot be None")

    try:
        result = subprocess.run(
            [
                "openssl",
                "enc",
                "-aes-128-cbc",
                "-K",
                AES_KEY.encode("utf-8").hex(),
                "-iv",
                AES_IV.encode("utf-8").hex(),
                "-base64",
                "-A",
            ],
            input=password.encode("utf-8"),
            capture_output=True,
            check=True,
        )
    except FileNotFoundError as exc:
        raise MesApiError("openssl command is required for MES password encryption") from exc
    except subprocess.CalledProcessError as exc:
        raise MesApiError(exc.stderr.decode("utf-8", errors="ignore").strip() or "openssl encryption failed") from exc
    return result.stdout.decode("utf-8").strip()


class MesApiClient:
    def __init__(
        self,
        *,
        base_url: str,
        username: str,
        password: str,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = normalize_mes_api_base_url(base_url)
        self.username = username
        self.password = password
        self.timeout = timeout
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers.update({"Accept": "application/json, text/plain, */*"})
        self.token: MesToken | None = None

    def login(self) -> dict[str, Any]:
        response = self.request(
            "POST",
            "/user/login",
            json_body={
                "username": self.username,
                "password": encrypt_password(self.password),
            },
            authenticate=False,
        )
        data = self._extract_data(response)
        token = data.get("token")
        if not isinstance(token, dict):
            raise MesApiError(f"Unexpected login response: {response}")

        token_name = str(token.get("tokenName") or "").strip()
        token_value = str(token.get("tokenValue") or "").strip()
        if not token_name or not token_value:
            raise MesApiError(f"Login token is missing: {response}")

        self.token = MesToken(token_name=token_name, token_value=token_value)
        self.session.headers[token_name] = token_value
        return response

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any | None = None,
        data: Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        authenticate: bool = True,
    ) -> Any:
        response = self._request_raw(
            method=method.upper(),
            path=path,
            params=params,
            json_body=json_body,
            data=data,
            files=files,
            authenticate=authenticate,
        )
        return self._parse_response(response)

    def create_production_order(self, payload: Mapping[str, Any]) -> Any:
        return self.request("POST", "/production-order", json_body=dict(payload))

    def import_production_order(
        self,
        *,
        production_type: str,
        creator: str,
        file_path: str | Path,
        field_name: str = "file",
    ) -> Any:
        upload_path = Path(file_path)
        content_type = mimetypes.guess_type(upload_path.name)[0] or "application/octet-stream"
        with upload_path.open("rb") as handle:
            return self.request(
                "POST",
                f"/production-order/file/{production_type}/{creator}",
                files={field_name: (upload_path.name, handle, content_type)},
            )

    def import_production_order_data(
        self,
        *,
        production_type: str,
        creator: str,
        file_path: str | Path,
        field_name: str = "file",
    ) -> dict[str, Any]:
        response = self.import_production_order(
            production_type=production_type,
            creator=creator,
            file_path=file_path,
            field_name=field_name,
        )
        return self._extract_data(response)

    def create_quote_order(
        self,
        *,
        production_order_id: int,
        extra_payload: Mapping[str, Any] | None = None,
    ) -> Any:
        payload = dict(extra_payload or {})
        payload["productionOrderId"] = production_order_id
        return self.request("POST", "/quote-order", json_body=payload)

    def calc_quote_price(self, *, quote_order_number: str, discount: float) -> Any:
        return self.request("PUT", f"/quote-order/calc-price/{quote_order_number}/{discount}")

    def update_quote_price(self, *, quote_order_number: str) -> Any:
        return self.request("PUT", f"/quote-order/updatePrice/{quote_order_number}")

    def calc_quote_price_and_persist(self, *, quote_order_number: str, discount: float) -> dict[str, Any]:
        calculated = self.calc_quote_price(quote_order_number=quote_order_number, discount=discount)
        persisted = self.update_quote_price(quote_order_number=quote_order_number)
        return {
            "calculated": calculated,
            "persisted": persisted,
        }

    @staticmethod
    def is_tolerable_quote_pricing_error(exc: Exception) -> bool:
        return "价格不能小于单价总价" in str(exc)

    def calc_quote_freight(self, *, quote_order_number: str, freight: float) -> Any:
        return self.request("PUT", f"/quote-order/calc-freight/{quote_order_number}/{freight}")

    def confirm_production_order(self, *, production_order_number: str, signer: str) -> Any:
        return self.request("GET", f"/production-order/confirmed/{production_order_number}/{signer}")

    def export_quote_excel(
        self,
        *,
        quote_order_number: str,
        output_dir: str | Path,
        english: bool = False,
        filename: str | None = None,
    ) -> Path:
        response = self._request_raw(
            "GET",
            f"/quote-order/export-QUOTE/{quote_order_number}/{1 if english else 0}",
        )
        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            payload = self._parse_response(response)
            raise MesApiError(f"Quote export returned JSON instead of workbook: {payload}")
        if not response.ok:
            raise self._build_response_error(response)

        target_dir = Path(output_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        resolved_name = filename or self._resolve_download_filename(
            response=response,
            fallback=f"{quote_order_number}_报价单.xlsx",
        )
        target_path = self._unique_path(target_dir / self._safe_filename(resolved_name))
        target_path.write_bytes(response.content)
        return target_path

    def create_and_price_quote_order(
        self,
        *,
        production_order_id: int,
        discount: float = 1.0,
        freight: float = 0.0,
        extra_payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        created = self.create_quote_order(
            production_order_id=production_order_id,
            extra_payload=extra_payload,
        )
        created_data = self._extract_data(created)
        quote_order_number = str(created_data.get("quoteOrderNumber") or "").strip()
        if not quote_order_number:
            raise MesApiError(f"Quote order number missing in create response: {created}")

        freight_result = None
        priced_error = None
        priced = None
        try:
            priced = self.calc_quote_price_and_persist(
                quote_order_number=quote_order_number,
                discount=discount,
            )
        except MesApiError as exc:
            if not self.is_tolerable_quote_pricing_error(exc):
                raise
            priced = None
            priced_error = str(exc)
        if freight != 0:
            freight_result = self.calc_quote_freight(
                quote_order_number=quote_order_number,
                freight=freight,
            )

        return {
            "created": created,
            "priced": priced,
            "priced_error": priced_error,
            "freight": freight_result,
        }

    def create_price_and_export_quote_order(
        self,
        *,
        production_order_id: int,
        output_dir: str | Path,
        discount: float = 1.0,
        freight: float = 0.0,
        english: bool = False,
        extra_payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        pipeline = self.create_and_price_quote_order(
            production_order_id=production_order_id,
            discount=discount,
            freight=freight,
            extra_payload=extra_payload,
        )
        created_data = self._extract_data(pipeline["created"])
        quote_order_number = str(created_data.get("quoteOrderNumber") or "").strip()
        if not quote_order_number:
            raise MesApiError(f"Quote order number missing in create response: {pipeline['created']}")

        export_path = self.export_quote_excel(
            quote_order_number=quote_order_number,
            output_dir=output_dir,
            english=english,
        )
        pipeline["quote_order_number"] = quote_order_number
        pipeline["quote_export_path"] = str(export_path)
        return pipeline

    def close(self) -> None:
        self.session.close()

    def _request_raw(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any | None = None,
        data: Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        authenticate: bool = True,
    ) -> requests.Response:
        if authenticate and self.token is None:
            self.login()

        return self.session.request(
            method=method.upper(),
            url=self._build_url(path),
            params=params,
            json=json_body,
            data=data,
            files=files,
            timeout=self.timeout,
        )

    def _build_url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        if not path.startswith("/"):
            path = f"/{path}"
        return f"{self.base_url}{path}"

    def _parse_response(self, response: requests.Response) -> Any:
        content_type = response.headers.get("content-type", "")
        if "application/json" not in content_type:
            if not response.ok:
                raise self._build_response_error(response)
            return response.text

        payload = response.json()
        if response.ok and not isinstance(payload, dict):
            return payload

        status = payload.get("status") if isinstance(payload, dict) else None
        if response.ok and status in (None, 200):
            return payload

        message = ""
        if isinstance(payload, dict):
            message = str(payload.get("message") or payload.get("error") or "").strip()
        if not message:
            message = response.text
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, list) and data and all(isinstance(item, dict) for item in data):
                if any(item.get("fullCellRef") or item.get("message") for item in data):
                    raise MesApiValidationError(f"{response.status_code} {response.reason}: {message}", data)
        raise MesApiError(f"{response.status_code} {response.reason}: {message}")

    @staticmethod
    def _build_response_error(response: requests.Response) -> MesApiError:
        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                message = str(payload.get("message") or payload.get("error") or "").strip()
                if message:
                    return MesApiError(f"{response.status_code} {response.reason}: {message}")
        return MesApiError(f"{response.status_code} {response.reason}: {response.text}")

    @staticmethod
    def _extract_data(payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise MesApiError(f"Unexpected response payload: {payload!r}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise MesApiError(f"Response does not contain an object data field: {payload}")
        return data

    @staticmethod
    def _resolve_download_filename(*, response: requests.Response, fallback: str) -> str:
        disposition = response.headers.get("content-disposition", "")
        for chunk in disposition.split(";"):
            value = chunk.strip()
            if value.lower().startswith("filename*="):
                _, encoded = value.split("=", 1)
                return unquote(encoded.split("''", 1)[-1].strip('"')) or fallback
            if value.lower().startswith("filename="):
                _, raw = value.split("=", 1)
                return raw.strip().strip('"') or fallback
        return fallback

    @staticmethod
    def _safe_filename(name: str) -> str:
        value = name.strip().replace("\x00", "")
        for char in "\\/:*?\"<>|\r\n\t":
            value = value.replace(char, "_")
        return (value or "download.xlsx")[:255]

    @staticmethod
    def _unique_path(path: Path) -> Path:
        if not path.exists():
            return path
        stem = path.stem
        suffix = path.suffix
        index = 1
        while True:
            candidate = path.with_name(f"{stem}_{index}{suffix}")
            if not candidate.exists():
                return candidate
            index += 1


def load_json_file(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))
