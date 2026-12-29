from swapper import swappable_setting

from .base.models import AbstractNotification


class Notification(AbstractNotification):
    class Meta(AbstractNotification.Meta):
        abstract = False
        swappable = swappable_setting("notifications", "Notification")

    def naturalday(self):
        """
        Shortcut for the ``humanize``.
        Take a parameter humanize_type. This parameter control the which humanize method use.
        Return ``today``, ``yesterday`` ,``now``, ``2 seconds ago``etc.
        """
        from django.contrib.humanize.templatetags.humanize import naturalday

        return naturalday(self.timestamp)

    def naturaltime(self):
        from django.contrib.humanize.templatetags.humanize import naturaltime

        return naturaltime(self.timestamp)

    def get_translated_verb(self):
        from django.utils.translation import gettext

        params = (self.data or {}).get("verb_params") or {}
        text = gettext(self.verb)
        return text % params if params else text

    @property
    def sender_name(self):
        """
        Who the notification is shown as coming from.

        The actor is usually an employee, sometimes a login. A login that belongs
        to no employee (the bot, or the superuser scheduled jobs fall back to)
        is the system itself, not an anonymous person.
        """
        from django.contrib.auth import get_user_model
        from django.utils.translation import gettext

        actor = self.actor
        if getattr(actor, "employee_first_name", None):
            return actor.get_full_name()
        label = (self.data or {}).get("label")
        if label:
            return gettext(label)
        if isinstance(actor, get_user_model()):
            employee = getattr(actor, "employee_get", None)
            return employee.get_full_name() if employee else gettext("System")
        return str(actor) if actor else gettext("Anonymous")
