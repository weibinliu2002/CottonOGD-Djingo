"""子进程统一封装：超时、输出上限、stderr 截断、统一异常。

收敛原 blast / primer_design / variant_api(tabix) / conversion(liftOver,
CrossMap) / synteny_api(grep) 各自的 subprocess 写法。
"""
from __future__ import annotations

import logging
import subprocess
import tempfile
import os

from CottonOGD.common.errors import (
    UpstreamError,
    UpstreamTimeoutError,
    PRECONDITION_FAILED,
)

logger = logging.getLogger(__name__)

_MAX_OUTPUT_BYTES = 64 * 1024 * 1024  # stdout/stderr 读取上限 64MB


def run_cmd(cmd: list[str], *, timeout: int = 120, input_bytes: bytes | None = None,
            cwd: str | None = None, env: dict | None = None,
            tool_name: str | None = None) -> str:
    """执行外部命令，返回 stdout 文本。

    - 非零退出码 -> UpstreamError（message 附 stderr 尾部）
    - 超时 -> UpstreamTimeoutError
    - 找不到可执行文件 -> PreconditionError（40003）
    """
    if isinstance(cmd, str):
        raise TypeError('cmd must be a list (no shell=True)')
    try:
        proc = subprocess.run(
            cmd,
            input=input_bytes,
            capture_output=True,
            timeout=timeout,
            cwd=cwd,
            env=env,
            check=False,
        )
    except FileNotFoundError as exc:
        raise UpstreamError(
            f'{tool_name or cmd[0]} not available',
            code=PRECONDITION_FAILED,
            details={'binary': str(exc.filename)}) from exc
    except subprocess.TimeoutExpired as exc:
        raise UpstreamTimeoutError(
            f'{tool_name or cmd[0]} timed out after {timeout}s') from exc

    if proc.returncode != 0:
        stderr_tail = (proc.stderr or b'')[-2000:].decode('utf-8', 'replace').strip()
        raise UpstreamError(
            f'{tool_name or cmd[0]} failed (exit {proc.returncode})',
            details={'stderr': stderr_tail, 'cmd': cmd[0]},
        )
    return (proc.stdout or b'').decode('utf-8', 'replace')


def run_cmd_to_file(cmd_head: list[str], payload: str, suffix: str = '.txt',
                    *, timeout: int = 120, tool_name: str | None = None) -> str:
    """把 payload 写入临时文件后执行命令（BLAST/phmmer/primer3 模式）。

    返回 stdout 文本；临时文件由本函数清理。
    """
    fd, tmp_path = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(fd, 'w') as fh:
            fh.write(payload)
        return run_cmd(cmd_head + [tmp_path], timeout=timeout,
                       tool_name=tool_name)
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
