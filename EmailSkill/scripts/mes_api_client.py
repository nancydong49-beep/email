from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.adapters.mes.api_client import MesApiClient, MesApiError, load_json_file


def parse_key_value(items: list[str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"Expected KEY=VALUE, got: {item}")
        key, value = item.split("=", 1)
        result[key] = value
    return result


def build_client(args: argparse.Namespace) -> MesApiClient:
    return MesApiClient(
        base_url=args.base_url,
        username=args.username,
        password=args.password,
        timeout=args.timeout,
    )


def print_payload(payload: Any) -> None:
    if isinstance(payload, (dict, list)):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(payload)


def handle_login(args: argparse.Namespace) -> None:
    client = build_client(args)
    print_payload(client.login())


def handle_request(args: argparse.Namespace) -> None:
    client = build_client(args)
    query = parse_key_value(args.query)
    body = load_json_file(args.body_file) if args.body_file else None
    files = None
    if args.form_file:
        files = {}
        for field_name, file_path in parse_key_value(args.form_file).items():
            path = Path(file_path)
            files[field_name] = (path.name, path.open("rb"))
    try:
        response = client.request(
            args.method,
            args.path,
            params=query or None,
            json_body=body,
            files=files,
        )
    finally:
        if files:
            for _, file_tuple in files.items():
                file_tuple[1].close()
    print_payload(response)


def handle_create_production_order(args: argparse.Namespace) -> None:
    client = build_client(args)
    body = load_json_file(args.body_file)
    print_payload(client.create_production_order(body))


def handle_import_production_order(args: argparse.Namespace) -> None:
    client = build_client(args)
    print_payload(
        client.import_production_order(
            production_type=args.production_type,
            creator=args.creator,
            file_path=args.file,
            field_name=args.field_name,
        )
    )


def handle_create_quote_order(args: argparse.Namespace) -> None:
    client = build_client(args)
    extra_payload = load_json_file(args.body_file) if args.body_file else None
    print_payload(
        client.create_quote_order(
            production_order_id=args.production_order_id,
            extra_payload=extra_payload,
        )
    )


def handle_calc_quote_price(args: argparse.Namespace) -> None:
    client = build_client(args)
    print_payload(
        client.calc_quote_price_and_persist(
            quote_order_number=args.quote_order_number,
            discount=args.discount,
        )
    )


def handle_calc_quote_freight(args: argparse.Namespace) -> None:
    client = build_client(args)
    print_payload(
        client.calc_quote_freight(
            quote_order_number=args.quote_order_number,
            freight=args.freight,
        )
    )


def handle_create_quote_pipeline(args: argparse.Namespace) -> None:
    client = build_client(args)
    extra_payload = load_json_file(args.body_file) if args.body_file else None
    print_payload(
        client.create_and_price_quote_order(
            production_order_id=args.production_order_id,
            discount=args.discount,
            freight=args.freight,
            extra_payload=extra_payload,
        )
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MES HTTP API client")
    parser.add_argument("--base-url", default=os.getenv("MES_BASE_URL", os.getenv("DY_WEB_URL", "")))
    parser.add_argument("--username", default=os.getenv("MES_USERNAME", os.getenv("DY_WEB_USER")))
    parser.add_argument("--password", default=os.getenv("MES_PASSWORD", os.getenv("DY_WEB_PASSWORD")))
    parser.add_argument("--timeout", type=float, default=float(os.getenv("MES_TIMEOUT", "30")))

    subparsers = parser.add_subparsers(dest="command", required=True)

    login_parser = subparsers.add_parser("login", help="Login and print the raw login response")
    login_parser.set_defaults(func=handle_login)

    request_parser = subparsers.add_parser("request", help="Send an authenticated MES API request")
    request_parser.add_argument("method")
    request_parser.add_argument("path")
    request_parser.add_argument("--query", action="append", help="Query param as KEY=VALUE")
    request_parser.add_argument("--body-file", help="JSON body file")
    request_parser.add_argument("--form-file", action="append", help="Multipart file as FIELD=/path/to/file")
    request_parser.set_defaults(func=handle_request)

    create_order_parser = subparsers.add_parser("create-production-order", help="Create a production order from a JSON body file")
    create_order_parser.add_argument("--body-file", required=True, help="JSON body file")
    create_order_parser.set_defaults(func=handle_create_production_order)

    import_order_parser = subparsers.add_parser("import-production-order", help="Import a production order from an Excel file")
    import_order_parser.add_argument("--type", dest="production_type", required=True, help="Production type such as SINGLE or WHOLE_GENE")
    import_order_parser.add_argument("--creator", required=True, help="Creator username used in the import path")
    import_order_parser.add_argument("--file", required=True, help="Excel file path")
    import_order_parser.add_argument("--field-name", default="file", help="Multipart file field name")
    import_order_parser.set_defaults(func=handle_import_production_order)

    create_quote_parser = subparsers.add_parser("create-quote-order", help="Create a quote order from a confirmed production order")
    create_quote_parser.add_argument("--production-order-id", type=int, required=True)
    create_quote_parser.add_argument("--body-file", help="Optional JSON body merged into the quote payload")
    create_quote_parser.set_defaults(func=handle_create_quote_order)

    calc_quote_parser = subparsers.add_parser("calc-quote-price", help="Calculate quote pricing and persist the result")
    calc_quote_parser.add_argument("--quote-order-number", required=True)
    calc_quote_parser.add_argument("--discount", type=float, default=1.0, help="Discount multiplier, for example 1.0 means 100%%")
    calc_quote_parser.set_defaults(func=handle_calc_quote_price)

    calc_freight_parser = subparsers.add_parser("calc-quote-freight", help="Calculate and persist quote freight")
    calc_freight_parser.add_argument("--quote-order-number", required=True)
    calc_freight_parser.add_argument("--freight", type=float, required=True)
    calc_freight_parser.set_defaults(func=handle_calc_quote_freight)

    pipeline_parser = subparsers.add_parser(
        "create-quote-pipeline",
        help="Create a quote order, calculate price, persist it, and optionally calculate freight",
    )
    pipeline_parser.add_argument("--production-order-id", type=int, required=True)
    pipeline_parser.add_argument("--discount", type=float, default=1.0, help="Discount multiplier, for example 1.0 means 100%%")
    pipeline_parser.add_argument("--freight", type=float, default=0.0)
    pipeline_parser.add_argument("--body-file", help="Optional JSON body merged into the quote payload")
    pipeline_parser.set_defaults(func=handle_create_quote_pipeline)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.func(args)
    except MesApiError as exc:
        parser.exit(status=1, message=f"{exc}\n")


if __name__ == "__main__":
    main()
