"""Meilisearch 客户端薄封装：统一从 config/meilisearch_config.py 取客户端。

server/search 与各域共享；索引元数据仍在 MeilisearchConfig.INDEX_META。
"""
from __future__ import annotations

from CottonOGD.config.meilisearch_config import MeilisearchConfig


def get_client(use_master: bool = False):
    """Meilisearch 客户端（frontend key 优先，可强制 master）。"""
    return MeilisearchConfig.get_client(use_master=use_master)


def index_name_genemaster() -> str:
    return MeilisearchConfig.INDEX_NAME


def index_name_family() -> str:
    return MeilisearchConfig.FAMILY_INDEX_NAME


def allowed_indexes() -> frozenset:
    return MeilisearchConfig.allowed_indexes()


def index_meta() -> dict:
    return MeilisearchConfig.INDEX_META
