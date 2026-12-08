"""Pulling interviews and applications in from your calendar and inbox.

Two sources, deliberately chosen to avoid Google OAuth:

  * `calendar_ics` - your Google Calendar's private "secret address in iCal format".
    One URL, no Cloud project, no consent screen, no token to refresh.
  * `mailbox` - Gmail over IMAP with an app password. App passwords do not expire.

Both are read-only and run entirely on this machine. The alternative, OAuth with
`gmail.readonly`, expires its refresh token after 7 days while the app sits in Testing,
and escaping that needs Google's full verification review - unworkable for a personal tool.
"""

from .runner import sync_all  # noqa: F401
