"""Unified, modern, dismissible notifications and toast alerts for Zatona."""

from __future__ import annotations

import html
import re
import uuid
from typing import Literal

import streamlit as st

AlertLevel = Literal["success", "error", "warning", "info"]

_LEVEL_META: dict[AlertLevel, dict[str, str]] = {
    "success": {
        "icon": "fa-solid fa-circle-check",
        "default_title": "Success",
    },
    "error": {
        "icon": "fa-solid fa-circle-exclamation",
        "default_title": "Something went wrong",
    },
    "warning": {
        "icon": "fa-solid fa-triangle-exclamation",
        "default_title": "Attention",
    },
    "info": {
        "icon": "fa-solid fa-circle-info",
        "default_title": "Note",
    },
}

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


def _format_message_html(message: str) -> str:
    """Escape HTML safely while preserving simple **bold** emphasis."""
    escaped = html.escape(str(message), quote=True)
    return _BOLD_RE.sub(r"<strong>\1</strong>", escaped)


def format_user_error(exc: Exception | str, context: str = "") -> str:
    """Translate technical exceptions into clear, actionable user-friendly messages."""
    raw = str(exc or "").strip()
    lower = raw.lower()
    exc_type = type(exc).__name__.lower() if isinstance(exc, Exception) else ""

    if any(k in lower for k in ("password authentication failed", "connection to server", "could not connect", "psycopg2", "operationalerror", "connection refused")):
        return "Could not connect to the database. Please make sure PostgreSQL is running and your .env settings are correct."

    if any(k in lower for k in ("gemini_api_key", "api key not valid", "api_key", "invalid_argument", "permission_denied", "unauthorized", "403", "401")):
        return "AI service authentication failed. Please check your Gemini API key in .env or switch on Demo Mode."

    if any(k in lower for k in ("429", "resource_exhausted", "quota", "rate limit", "too many requests")):
        return "The AI service is currently busy or reached its rate limit. Please wait a moment and try again, or use Demo Mode."

    if any(k in lower for k in ("timeout", "timed out", "connectionerror", "name resolution", "network")):
        return "Network connection timed out while contacting the service. Please check your internet connection and try again."

    if "permissionerror" in exc_type or any(k in lower for k in ("password-protected", "encrypted", "locked")):
        return "This PDF file is password-protected or locked. Please upload an unlocked PDF file."

    if "filenotfounderror" in exc_type or "no such file" in lower:
        return "The file could not be found. Please re-upload your PDF and try again."

    if any(k in lower for k in ("cairo", "pango", "gobject", "weasyprint", "gtk")) or (
        "oserror" in exc_type and "pdf" in context.lower()
    ):
        return "The PDF generator could not start on this system. Please check that WeasyPrint dependencies are installed."

    if "pdfextractionerror" in exc_type or any(k in lower for k in ("0 pages", "not a .pdf", "invalid pdf", "empty pdf")):
        return "We could not read this PDF file. Please make sure it is a valid, non-empty PDF."

    if raw:
        # Keep concise, strip noisy Python class prefixes if any
        clean = raw.splitlines()[0].strip()
        if len(clean) > 220:
            clean = clean[:217].rstrip() + "..."
        return f"{context}: {clean}" if context else clean

    return f"{context}. Please try again." if context else "An unexpected error occurred. Please try again."


def inject_notification_styles() -> None:
    """Inject modern CSS for inline alerts, corner toast stack, animations, and mobile responsiveness."""
    st.html(
        """
        <style>
        @keyframes znAlertIn {
            0% {
                opacity: 0;
                transform: translateY(-6px) scale(0.985);
            }
            100% {
                opacity: 1;
                transform: translateY(0) scale(1);
            }
        }

        @keyframes znToastLifecycle {
            0% {
                opacity: 0;
                transform: translateX(24px) scale(0.96);
                max-height: 160px;
                margin-bottom: 0.65rem;
            }
            8% {
                opacity: 1;
                transform: translateX(0) scale(1);
                max-height: 160px;
                margin-bottom: 0.65rem;
            }
            86% {
                opacity: 1;
                transform: translateX(0) scale(1);
                max-height: 160px;
                margin-bottom: 0.65rem;
            }
            96% {
                opacity: 0;
                transform: translateX(24px) scale(0.96);
                max-height: 160px;
                margin-bottom: 0.65rem;
            }
            100% {
                opacity: 0;
                transform: translateX(24px) scale(0.96);
                max-height: 0;
                margin-bottom: 0;
                padding-top: 0;
                padding-bottom: 0;
                border-width: 0;
                visibility: hidden;
                pointer-events: none;
            }
        }

        @keyframes znToastProgress {
            0% { width: 100%; }
            100% { width: 0%; }
        }

        /* Pure-CSS dismissible toggle */
        .zn-close-toggle {
            position: absolute;
            opacity: 0;
            pointer-events: none;
            width: 0;
            height: 0;
        }
        .zn-close-toggle:checked + .zn-alert,
        .zn-close-toggle:checked + .zn-toast {
            display: none !important;
        }

        /* Inline Alert Card */
        .zn-alert-wrap {
            margin: 0.45rem 0 0.75rem 0;
        }
        .zn-alert {
            display: flex;
            align-items: flex-start;
            gap: 0.75rem;
            padding: 0.85rem 1rem;
            border-radius: 0.75rem;
            border: 1px solid transparent;
            border-left-width: 4px;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05);
            animation: znAlertIn 0.28s cubic-bezier(0.16, 1, 0.3, 1) both;
            font-size: 0.92rem;
            line-height: 1.48;
            position: relative;
        }
        .zn-alert-icon {
            font-size: 1.15rem;
            margin-top: 0.1rem;
            flex-shrink: 0;
        }
        .zn-alert-body {
            flex: 1;
            min-width: 0;
            word-break: break-word;
        }
        .zn-alert-title {
            font-weight: 700;
            font-size: 0.94rem;
            margin-bottom: 0.12rem;
        }
        .zn-alert-msg {
            font-weight: 500;
            opacity: 0.95;
        }
        .zn-close-btn {
            cursor: pointer;
            background: transparent;
            border: none;
            color: inherit;
            opacity: 0.55;
            font-size: 1rem;
            line-height: 1;
            padding: 0.15rem 0.3rem;
            border-radius: 0.35rem;
            transition: opacity 0.15s ease, background 0.15s ease;
            flex-shrink: 0;
            user-select: none;
        }
        .zn-close-btn:hover {
            opacity: 1;
            background: rgba(15, 23, 42, 0.08);
        }

        /* Semantic Colors */
        .zn-level-success {
            background: #ECFDF5;
            border-color: #A7F3D0;
            border-left-color: #10B981;
            color: #065F46;
        }
        .zn-level-success .zn-alert-icon,
        .zn-level-success .zn-toast-icon {
            color: #10B981;
        }
        .zn-level-success .zn-toast-bar {
            background: #10B981;
        }

        .zn-level-error {
            background: #FEF2F2;
            border-color: #FECACA;
            border-left-color: #EF4444;
            color: #991B1B;
        }
        .zn-level-error .zn-alert-icon,
        .zn-level-error .zn-toast-icon {
            color: #EF4444;
        }
        .zn-level-error .zn-toast-bar {
            background: #EF4444;
        }

        .zn-level-warning {
            background: #FFFBEB;
            border-color: #FDE68A;
            border-left-color: #F59E0B;
            color: #92400E;
        }
        .zn-level-warning .zn-alert-icon,
        .zn-level-warning .zn-toast-icon {
            color: #F59E0B;
        }
        .zn-level-warning .zn-toast-bar {
            background: #F59E0B;
        }

        .zn-level-info {
            background: #EEF2FF;
            border-color: #C7D2FE;
            border-left-color: #4F46E5;
            color: #312E81;
        }
        .zn-level-info .zn-alert-icon,
        .zn-level-info .zn-toast-icon {
            color: #4F46E5;
        }
        .zn-level-info .zn-toast-bar {
            background: #4F46E5;
        }

        /* Fixed Corner Toast Stack */
        .zn-toast-stack {
            position: fixed;
            top: 4.1rem;
            right: 1.25rem;
            z-index: 999999;
            width: min(23.5rem, calc(100vw - 2rem));
            display: flex;
            flex-direction: column;
            pointer-events: none;
        }
        .zn-toast {
            pointer-events: auto;
            position: relative;
            overflow: hidden;
            display: flex;
            align-items: flex-start;
            gap: 0.7rem;
            padding: 0.85rem 0.95rem 0.95rem 0.95rem;
            border-radius: 0.8rem;
            border: 1px solid transparent;
            border-left-width: 4px;
            box-shadow: 0 10px 25px -5px rgba(15, 23, 42, 0.16), 0 4px 10px -4px rgba(15, 23, 42, 0.08);
            backdrop-filter: blur(8px);
            font-size: 0.9rem;
            line-height: 1.42;
            animation: znToastLifecycle 4.6s cubic-bezier(0.16, 1, 0.3, 1) forwards;
        }
        .zn-toast:hover,
        .zn-toast:hover .zn-toast-bar {
            animation-play-state: paused;
        }
        .zn-toast-icon {
            font-size: 1.15rem;
            margin-top: 0.08rem;
            flex-shrink: 0;
        }
        .zn-toast-bar {
            position: absolute;
            left: 0;
            bottom: 0;
            height: 3px;
            animation: znToastProgress 4.1s linear forwards;
        }

        /* Dark theme support */
        @media (prefers-color-scheme: dark) {
            .zn-level-success { background: #064E3B; border-color: #065F46; color: #D1FAE5; }
            .zn-level-error { background: #7F1D1D; border-color: #991B1B; color: #FEE2E2; }
            .zn-level-warning { background: #78350F; border-color: #92400E; color: #FEF3C7; }
            .zn-level-info { background: #1E1B4B; border-color: #312E81; color: #E0E7FF; }
            .zn-close-btn:hover { background: rgba(255, 255, 255, 0.12); }
        }

        /* Mobile Responsive */
        @media (max-width: 640px) {
            .zn-toast-stack {
                top: auto;
                bottom: 0.85rem;
                left: 0.75rem;
                right: 0.75rem;
                width: auto;
            }
            .zn-alert {
                padding: 0.75rem 0.85rem;
                font-size: 0.88rem;
            }
        }
        </style>
        """
    )


def show_alert(
    level: AlertLevel,
    message: str,
    title: str | None = None,
) -> None:
    """Render a modern, dismissible inline alert card."""
    meta = _LEVEL_META.get(level, _LEVEL_META["info"])
    toggle_id = f"zn_alert_{uuid.uuid4().hex[:10]}"
    title_html = (
        f'<div class="zn-alert-title">{html.escape(title)}</div>'
        if title
        else ""
    )
    msg_html = _format_message_html(message)

    st.html(
        f"""
        <div class="zn-alert-wrap">
            <input type="checkbox" id="{toggle_id}" class="zn-close-toggle" />
            <div class="zn-alert zn-level-{level}" role="alert">
                <i class="zn-alert-icon {meta['icon']}" aria-hidden="true"></i>
                <div class="zn-alert-body">
                    {title_html}
                    <div class="zn-alert-msg">{msg_html}</div>
                </div>
                <label for="{toggle_id}" class="zn-close-btn" title="Dismiss" aria-label="Dismiss notification">
                    <i class="fa-solid fa-xmark"></i>
                </label>
            </div>
        </div>
        """
    )


def queue_toast(
    level: AlertLevel,
    message: str,
    title: str | None = None,
) -> None:
    """Queue a toast notification so it renders cleanly even across st.rerun()."""
    queue = st.session_state.get("zn_toast_queue")
    if not isinstance(queue, list):
        queue = []
    queue.append(
        {
            "level": level,
            "message": message,
            "title": title,
        }
    )
    st.session_state["zn_toast_queue"] = queue


def render_toasts() -> None:
    """Render all queued toast notifications in the corner stack and clear the queue."""
    queue = st.session_state.get("zn_toast_queue")
    if not queue:
        return

    items_html: list[str] = []
    for item in queue:
        level: AlertLevel = item.get("level", "info")
        meta = _LEVEL_META.get(level, _LEVEL_META["info"])
        title = item.get("title") or meta["default_title"]
        message = item.get("message", "")
        toggle_id = f"zn_toast_{uuid.uuid4().hex[:10]}"
        items_html.append(
            f"""
            <div>
                <input type="checkbox" id="{toggle_id}" class="zn-close-toggle" />
                <div class="zn-toast zn-level-{level}" role="status">
                    <i class="zn-toast-icon {meta['icon']}" aria-hidden="true"></i>
                    <div class="zn-alert-body">
                        <div class="zn-alert-title">{html.escape(str(title))}</div>
                        <div class="zn-alert-msg">{_format_message_html(str(message))}</div>
                    </div>
                    <label for="{toggle_id}" class="zn-close-btn" title="Close" aria-label="Close toast">
                        <i class="fa-solid fa-xmark"></i>
                    </label>
                    <div class="zn-toast-bar"></div>
                </div>
            </div>
            """
        )

    st.session_state["zn_toast_queue"] = []
    st.html(f'<div class="zn-toast-stack">{"".join(items_html)}</div>')


def notify_success(
    message: str,
    title: str | None = None,
    *,
    toast: bool = False,
    inline: bool = True,
) -> None:
    """Display a green success alert and/or corner toast."""
    if inline:
        show_alert("success", message, title=title)
    if toast:
        queue_toast("success", message, title=title or "Success")


def notify_error(
    message: str,
    title: str | None = None,
    *,
    exc: Exception | None = None,
    toast: bool = False,
    inline: bool = True,
) -> None:
    """Display a red error alert with a clear user-friendly message."""
    display_msg = format_user_error(exc, context=message) if exc is not None else message
    if inline:
        show_alert("error", display_msg, title=title or "Error")
    if toast:
        queue_toast("error", display_msg, title=title or "Error")


def notify_warning(
    message: str,
    title: str | None = None,
    *,
    toast: bool = False,
    inline: bool = True,
) -> None:
    """Display an amber/orange warning alert and/or corner toast."""
    if inline:
        show_alert("warning", message, title=title)
    if toast:
        queue_toast("warning", message, title=title or "Warning")


def notify_info(
    message: str,
    title: str | None = None,
    *,
    toast: bool = False,
    inline: bool = True,
) -> None:
    """Display an indigo info alert and/or corner toast."""
    if inline:
        show_alert("info", message, title=title)
    if toast:
        queue_toast("info", message, title=title or "Info")
