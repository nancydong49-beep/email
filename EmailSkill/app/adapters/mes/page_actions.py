from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from app.core.paths import DEFAULT_OUTPUT_ROOT
from app.domain.models.autofix import StructuredError
from app.utils.serialization import extract_json_object


def log(message: str) -> None:
    print(message, flush=True)


def run_mes_excel_autofix(
    excel_path: Path,
    rag_corpus_dir: Optional[Path] = None,
    *,
    structured_errors: Optional[list[StructuredError]] = None,
) -> Path:
    base_dir = Path(__file__).resolve().parents[3]
    skill_script = base_dir / "scripts" / "mes_excel_autofix_skill.py"
    if not skill_script.exists():
        raise RuntimeError(f"未找到清洗脚本: {skill_script}")

    command = [
        "python",
        str(skill_script),
        "--excel",
        str(excel_path),
        "--output-dir",
        str(DEFAULT_OUTPUT_ROOT),
    ]
    if rag_corpus_dir:
        command.extend(["--rag-corpus-dir", str(rag_corpus_dir)])

    structured_error_file: Optional[Path] = None
    if structured_errors:
        structured_error_file = Path(
            tempfile.NamedTemporaryFile(prefix="mes_structured_errors_", suffix=".json", delete=False).name
        )
        structured_error_file.write_text(
            json_dumps([item.to_dict() for item in structured_errors]),
            encoding="utf-8",
        )
        command.extend(["--structured-errors-json", str(structured_error_file)])

    process_env = os.environ.copy()
    process_env.pop("MES_FIX_LLM_DISABLED", None)

    try:
        process = subprocess.run(command, capture_output=True, text=True, check=False, env=process_env)
    finally:
        if structured_error_file and structured_error_file.exists():
            structured_error_file.unlink(missing_ok=True)
    if process.returncode != 0:
        raise RuntimeError(f"mes_excel_autofix_skill执行失败: {process.stderr.strip() or process.stdout.strip()}")

    result = extract_json_object(process.stdout)
    if not result:
        raise RuntimeError("mes_excel_autofix_skill返回结果不可解析")

    if str(result.get("status", "")).strip() != "success":
        raise RuntimeError(f"mes_excel_autofix_skill未产出可自动修复结果: status={result.get('status', '')}")

    output_file = str(result.get("output_file", "")).strip()
    if not output_file:
        raise RuntimeError("mes_excel_autofix_skill未返回output_file")
    fixed_path = Path(output_file).expanduser().resolve()
    if not fixed_path.exists():
        raise RuntimeError(f"mes_excel_autofix_skill输出文件不存在: {fixed_path}")
    log(f"MES自动修复完成，输出文件: {fixed_path}")
    return fixed_path


def json_dumps(payload: object) -> str:
    import json

    return json.dumps(payload, ensure_ascii=False, indent=2)
