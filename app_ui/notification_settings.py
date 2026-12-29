"""Notification settings: a compact, user-friendly panel.

The default view answers the three questions a normal user has — which provider
is active, is it connected, and does a test message arrive — in a few lines.
All the technical setup (PowerShell commands, environment variables, credential
and worker management, troubleshooting) lives behind an "Advanced settings"
expander so it never overwhelms the default view.

Secrets are never shown: the bot token is never displayed, the chat id is only
ever shown masked, and the test-result text carries no credentials or URLs.
"""

from __future__ import annotations

import html
import os

import streamlit as st

from seatfinder import notifications
from seatfinder.notifications import NotificationProvider
from seatfinder.storage import AlertStore

from .components import dot, notice

_WORKER_CMD = r".\.venv\Scripts\python.exe -m seatfinder.worker"

# Internal provider names -> the label shown in the UI.
_PROVIDER_LABELS = {
    notifications.PROVIDER_TELEGRAM: "Telegram",
    notifications.PROVIDER_NTFY: "ntfy",
    notifications.PROVIDER_DISABLED: "Disabled",
}
_PROVIDER_ORDER = [
    notifications.PROVIDER_TELEGRAM,
    notifications.PROVIDER_NTFY,
    notifications.PROVIDER_DISABLED,
]


def render(store: AlertStore, notifier: NotificationProvider) -> None:
    _worker_status(store)
    st.divider()
    _notifications(notifier)


def _worker_status(store: AlertStore) -> None:
    online = store.worker_online()
    st.markdown("<div class='sf-h3'>Background worker</div>", unsafe_allow_html=True)
    if online:
        st.markdown(
            f"<div class='sf-monitor'>{dot('green')}<span class='label'>"
            "Monitoring active</span><span class='sub'>· scheduled checks are "
            "running</span></div>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f"<div class='sf-monitor off'>{dot('error')}<span class='label'>"
            "Monitoring offline</span><span class='sub'>· automatic checks are "
            "not running</span></div>",
            unsafe_allow_html=True,
        )
        st.caption(
            "Start the worker (or use `.\\start.ps1`) so alerts are checked on "
            "schedule. See Advanced settings below."
        )


def _notifications(notifier: NotificationProvider) -> None:
    st.markdown("<div class='sf-h3'>Mobile notifications</div>", unsafe_allow_html=True)

    active = notifications.provider_kind(notifier)
    if active not in _PROVIDER_LABELS:
        active = notifications.selected_provider_name()

    selected = st.radio(
        "Notification provider",
        _PROVIDER_ORDER,
        index=_PROVIDER_ORDER.index(active) if active in _PROVIDER_ORDER else 0,
        format_func=lambda name: (
            _PROVIDER_LABELS[name] + (" · active" if name == active else "")
        ),
        key="notif_provider",
        horizontal=True,
    )

    provider = _provider_for_selection(selected, notifier)
    _provider_card(selected, provider, active)
    _advanced_settings(selected)


def _provider_for_selection(
    selected: str, notifier: NotificationProvider
) -> NotificationProvider:
    """The provider to show status for and test with, for the chosen option.

    Prefer the live/active provider when it matches the selection (so a test
    goes through exactly what the worker uses) or when a test double was
    injected. Otherwise build the selected provider fresh from the environment,
    which lets you verify a provider before switching the worker to it.
    """
    kind = notifications.provider_kind(notifier)
    if kind == selected or kind == "":
        return notifier
    return notifications.build_provider(selected)


def _provider_card(selected: str, provider: NotificationProvider, active: str) -> None:
    label = _PROVIDER_LABELS[selected]

    if selected == notifications.PROVIDER_DISABLED:
        st.markdown(
            f"<div class='sf-conn'>{dot('expired')}<b>Disabled</b></div>",
            unsafe_allow_html=True,
        )
        st.caption(
            "Notifications are off. Monitoring still runs and results are still "
            "saved; you just will not get a push."
        )
        return

    if provider.configured:
        st.markdown(
            f"<div class='sf-conn good'>{dot('green')}<b>Connected</b></div>",
            unsafe_allow_html=True,
        )
        st.caption(f"Your ticket alerts will be delivered directly to {label}.")
        # describe() shows a masked chat id (Telegram) or the topic (ntfy);
        # it never contains the bot token.
        st.markdown(
            f"<div class='sf-conn'>{html.escape(provider.describe())}</div>",
            unsafe_allow_html=True,
        )
        if selected == notifications.PROVIDER_TELEGRAM:
            _credential_source_line()
    else:
        st.markdown(
            f"<div class='sf-conn bad'>{dot('error')}<b>Not connected</b></div>",
            unsafe_allow_html=True,
        )
        st.caption(
            f"{label} is not configured yet. Open Advanced settings below for "
            "the setup steps."
        )

    if selected != active and active in _PROVIDER_LABELS:
        notice(
            f"{label} is selected here for setup and testing. The worker is "
            f"currently using {_PROVIDER_LABELS[active]}; to switch, set "
            "SEATFINDER_NOTIFIER and restart.",
            "checking",
        )

    _test_button(provider, label)


def _credential_source_line() -> None:
    """Say where the active Telegram credentials came from (never a secret)."""
    source = (os.environ.get("SEATFINDER_CREDENTIALS_SOURCE") or "").strip().lower()
    if source == "keyring":
        st.caption(
            "🔒 Saved securely on this device (Windows Credential Manager). "
            "The bot token is never shown."
        )
    elif source == "env":
        st.caption(
            "Loaded from an environment variable for this session. Run "
            "`.\\setup.ps1` to save it securely for next time."
        )


def _test_button(provider: NotificationProvider, label: str) -> None:
    if st.button(
        "Send test notification",
        key="notif_test",
        disabled=not provider.configured,
    ):
        result = provider.send(notifications.test_message())
        _show_result(result, label)


def _show_result(result: notifications.NotificationResult, label: str) -> None:
    """Concise, secret-free feedback (no raw markup, no icon strings)."""
    if result.status == notifications.RESULT_NOT_CONFIGURED:
        st.info("This provider is not configured yet.")
    elif result.ok:
        st.success(f"Test notification sent. Accepted by {label}. Check your phone.")
    else:
        detail = (result.detail or "Please try again.").strip()
        st.error(f"Unable to send notification. {detail}")


# --------------------------------------------------------------------------- #
# Advanced settings (collapsed by default)
# --------------------------------------------------------------------------- #


def _advanced_settings(selected: str) -> None:
    with st.expander("Advanced settings"):
        if selected == notifications.PROVIDER_TELEGRAM:
            _telegram_advanced()
        elif selected == notifications.PROVIDER_NTFY:
            _ntfy_advanced()
        else:
            _disabled_advanced()
        st.markdown("**Start the worker manually**")
        st.caption("If you are not using `.\\start.ps1`, run the worker yourself:")
        st.code(_WORKER_CMD, language="powershell")
        st.caption(
            "Troubleshooting: if a test fails, confirm the worker terminal and "
            "the app were started with the same configuration, check your phone "
            "has the Telegram/ntfy app open, and that this machine has internet."
        )


def _telegram_advanced() -> None:
    st.markdown("**Set up or update Telegram (recommended)**")
    st.caption(
        "1. Open Telegram, create a bot with @BotFather, and copy the token. "
        "2. Open a chat with your bot and press Start. "
        "3. Get your numeric chat id from @userinfobot. "
        "4. Save them once in your OS credential store, then launch with one command."
    )
    st.code(
        ".\\setup.ps1     # enter the token (masked) and chat id, save securely\n"
        ".\\start.ps1     # launch the worker + app with notifications",
        language="powershell",
    )
    st.markdown("**Update or remove saved credentials**")
    st.code(
        ".\\setup.ps1\n"
        ".\\.venv\\Scripts\\python.exe -m seatfinder.setup_cli status\n"
        ".\\.venv\\Scripts\\python.exe -m seatfinder.setup_cli remove",
        language="powershell",
    )
    st.markdown("**Environment variables (one session, still supported)**")
    st.code(
        '$env:SEATFINDER_TELEGRAM_BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN"\n'
        '$env:SEATFINDER_TELEGRAM_CHAT_ID = "YOUR_TELEGRAM_CHAT_ID"\n'
        '$env:SEATFINDER_NOTIFIER = "telegram"',
        language="powershell",
    )


def _ntfy_advanced() -> None:
    st.markdown("**Set up ntfy**")
    st.caption(
        "Install the ntfy app and subscribe to the SAME topic. Use a long, "
        "unguessable topic name (anyone who knows a public topic can read it)."
    )
    st.code(
        '$env:SEATFINDER_NTFY_TOPIC = "YOUR_PRIVATE_NTFY_TOPIC"\n'
        '$env:SEATFINDER_NTFY_SERVER = "https://ntfy.sh"   # optional\n'
        '$env:SEATFINDER_NTFY_TOKEN = "YOUR_NTFY_TOKEN"     # optional, protected '
        "topics\n"
        '$env:SEATFINDER_NOTIFIER = "ntfy"',
        language="powershell",
    )
    st.caption("Subscribe on your phone: https://docs.ntfy.sh/subscribe/phone/")


def _disabled_advanced() -> None:
    st.markdown("**Turn notifications off**")
    st.caption("Monitoring keeps running and results are still saved.")
    st.code('$env:SEATFINDER_NOTIFIER = "disabled"', language="powershell")
