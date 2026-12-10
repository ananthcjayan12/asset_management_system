from django.apps import AppConfig, apps
from django.db.models.signals import post_migrate


def sync_roles(sender, **kwargs):
    """Keep the role groups (Security Officer, Director, DA, ...) and their permissions
    in step with apps/core/roles.py after every migrate, so a deploy never leaves a
    role missing or without its permissions."""
    last = [config for config in apps.get_app_configs() if config.models_module is not None][-1]
    if sender.label != last.label:
        return  # Wait until every app's permissions have been created.
    from .roles import ensure_groups
    ensure_groups()


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"

    def ready(self):
        post_migrate.connect(sync_roles, dispatch_uid="apps.core.sync_roles")
