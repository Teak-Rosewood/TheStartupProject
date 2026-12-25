import pytest
from tsp_worker.composition import build_notifier
from tsp_worker.settings import Settings


def test_real_mail_needs_its_own_signing_secret():
    with pytest.raises(ValueError, match="NOTIFY_SECRET"):
        build_notifier(Settings.from_env({}), {"SES_FROM": "News <news@example.com>"})
    build_notifier(Settings.from_env({}), {})
