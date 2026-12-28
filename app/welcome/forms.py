from flask_babel import lazy_gettext as _l
from wtforms import SubmitField

from app.auth.forms import LookForm, ProfileForm
from app.forms import BaseForm


class NameForm(ProfileForm):
    """Step 1: username and display name.

    It inherits everything from the profile page's form (the same username
    rules, the "already taken" check), and setting a field to None in a
    subclass removes it, so there's no avatar upload here.
    """
    avatar = None
    submit = SubmitField(_l("Next"))


class WelcomeLookForm(LookForm):
    """Step 2: the theme picker from the profile page."""
    submit = SubmitField(_l("Finish"))


class SkipForm(BaseForm):
    """Only the CSRF token, for "Skip the setup"."""
