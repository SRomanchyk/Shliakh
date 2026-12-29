from django.apps import AppConfig


class QueuesConfig(AppConfig):
    name = 'queues'
    verbose_name = 'Електронна черга на точках'

    def ready(self):
        from . import signals  # noqa: F401 — запис у черзі йде за кроками рейсу (post_save рейсу)
