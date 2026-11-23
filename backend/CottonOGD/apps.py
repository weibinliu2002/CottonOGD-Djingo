from django.apps import AppConfig


class CottonogdConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'CottonOGD'

    def ready(self):
        """Django 启动时注册 signals。"""
        # noqa: F401  导入触发信号注册
        import CottonOGD.server.infra.signals  # noqa: F401
        # allauth 邮箱确认链接确认成功后激活用户（与 /api/auth/verify-email/ 行为一致）
        import CottonOGD.server.infra.account_signals  # noqa: F401
        self._preload_conversion_chains()

    def _preload_conversion_chains(self):
        """可选：启动后在后台线程预构建 CrossMap chain 索引。

        由环境变量 ID_MAP_PRELOAD_CHAINS 控制：'1' 预热显式登记的链，
        'all' 预热所有已发现的链；未设置时不预热（首次请求才加载）。
        解析一条 14MB chain 约 26s，后台线程避免阻塞服务启动。
        """
        import os
        import threading

        scope = os.environ.get("ID_MAP_PRELOAD_CHAINS", "").strip().lower()
        if scope not in {"1", "true", "yes", "all"}:
            return
        scope = "all" if scope == "all" else "explicit"

        def _warm():
            try:
                from CottonOGD.server.conversion.service import preload_chains
                loaded = preload_chains(scope)
                import logging
                logging.getLogger(__name__).info(
                    "已预热 %d 个 chain 索引", len(loaded))
            except Exception:  # 预热失败不影响服务
                import logging
                logging.getLogger(__name__).exception("预热 chain 索引失败")

        threading.Thread(target=_warm, name="conversion-chain-preload",
                         daemon=True).start()
