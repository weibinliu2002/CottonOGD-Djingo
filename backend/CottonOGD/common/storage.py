"""文件存储根目录解析（原 server/file_manager_utils.py 的存储部分）。

models.FileRecord 与 api/files 共用；路径校验见 common/paths.py。
"""
import os

FILE_STORAGE_ROOT_FALLBACK = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))),
    'temp', 'files',
)


def resolve_storage_root() -> str:
    """返回可写的文件存储根目录（绝对路径）。

    优先 FILE_STORAGE_ROOT 环境变量；不可写时回退 backend/temp/files。
    """
    env_root = os.environ.get('FILE_STORAGE_ROOT')
    if env_root:
        candidate = os.path.abspath(env_root)
        try:
            os.makedirs(candidate, exist_ok=True)
            return candidate
        except OSError:
            pass
    os.makedirs(FILE_STORAGE_ROOT_FALLBACK, exist_ok=True)
    return FILE_STORAGE_ROOT_FALLBACK


def ensure_dir_exists(path: str) -> bool:
    os.makedirs(path, exist_ok=True)
    return True


def safe_is_dir(physical_dir: str) -> bool:
    return os.path.isdir(physical_dir)
