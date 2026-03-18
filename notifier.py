"""
Notification system: email (SMTP) and webhook (Discord/Slack compatible).
"""
import smtplib
import json
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime

import requests

from config import Config
from models import create_notification, get_setting

logger = logging.getLogger(__name__)


def send_email(subject, body_html, to_email=None):
    """Send email notification via SMTP."""
    smtp_server = get_setting("smtp_server") or Config.SMTP_SERVER
    smtp_username = get_setting("smtp_username") or Config.SMTP_USERNAME
    smtp_password = get_setting("smtp_password") or Config.SMTP_PASSWORD
    smtp_port = int(get_setting("smtp_port") or Config.SMTP_PORT or 587)
    to = to_email or get_setting("notification_email") or Config.NOTIFICATION_EMAIL

    if not smtp_server or not smtp_username:
        logger.warning("SMTP not configured, skipping email")
        return False

    if not to:
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[SiteUpXR] {subject}"
    msg["From"] = smtp_username
    msg["To"] = to
    msg.attach(MIMEText(body_html, "html"))

    try:
        with smtplib.SMTP(smtp_server, smtp_port) as server:
            server.ehlo()
            server.starttls()
            server.login(smtp_username, smtp_password)
            server.send_message(msg)
        logger.info(f"Email sent: {subject}")
        return True
    except Exception as e:
        logger.error(f"Email failed: {e}")
        return False


def send_webhook(message, url=None):
    """Send webhook notification (Discord/Slack compatible JSON)."""
    webhook_url = url or get_setting("webhook_url") or Config.WEBHOOK_URL
    if not webhook_url:
        logger.warning("Webhook URL not configured, skipping")
        return False

    payload = {"content": message, "text": message}  # content=Discord, text=Slack

    try:
        resp = requests.post(webhook_url, json=payload, timeout=10)
        resp.raise_for_status()
        logger.info(f"Webhook sent: {message[:80]}")
        return True
    except Exception as e:
        logger.error(f"Webhook failed: {e}")
        return False


def notify_site_down(site_name, url, error_msg):
    """Send notifications when a site goes down."""
    subject = f"ALERT: {site_name} is DOWN"
    body = f"""
    <div style="font-family: sans-serif; max-width: 600px;">
        <h2 style="color: #ef4444;">Site Down Alert</h2>
        <p><strong>{site_name}</strong> ({url}) is not responding.</p>
        <p><strong>Error:</strong> {error_msg}</p>
        <p><strong>Time:</strong> {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}</p>
        <hr>
        <p style="color: #666; font-size: 12px;">SiteUpXR Monitoring System</p>
    </div>
    """
    webhook_msg = f"🔴 **ALERT: {site_name} is DOWN**\n{url}\nError: {error_msg}"

    email_sent = send_email(subject, body)
    webhook_sent = send_webhook(webhook_msg)

    create_notification(None, "site_down", f"{site_name} is DOWN: {error_msg}")
    return email_sent or webhook_sent


def notify_site_recovered(site_name, url):
    """Send notifications when a site comes back up."""
    subject = f"RECOVERED: {site_name} is back UP"
    body = f"""
    <div style="font-family: sans-serif; max-width: 600px;">
        <h2 style="color: #22c55e;">Site Recovered</h2>
        <p><strong>{site_name}</strong> ({url}) is back online.</p>
        <p><strong>Time:</strong> {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}</p>
        <hr>
        <p style="color: #666; font-size: 12px;">SiteUpXR Monitoring System</p>
    </div>
    """
    webhook_msg = f"🟢 **RECOVERED: {site_name} is back UP**\n{url}"

    send_email(subject, body)
    send_webhook(webhook_msg)
    create_notification(None, "site_recovered", f"{site_name} is back UP")


def notify_visual_change(site_name, url, diff_percent, threshold):
    """Send notifications when visual diff exceeds threshold."""
    subject = f"VISUAL CHANGE: {site_name} ({diff_percent:.1f}%)"
    body = f"""
    <div style="font-family: sans-serif; max-width: 600px;">
        <h2 style="color: #f59e0b;">Visual Change Detected</h2>
        <p><strong>{site_name}</strong> ({url}) has changed visually.</p>
        <p><strong>Difference:</strong> {diff_percent:.1f}% (threshold: {threshold}%)</p>
        <p><strong>Time:</strong> {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}</p>
        <hr>
        <p style="color: #666; font-size: 12px;">SiteUpXR Monitoring System</p>
    </div>
    """
    webhook_msg = (
        f"🟡 **VISUAL CHANGE: {site_name}**\n{url}\n"
        f"Difference: {diff_percent:.1f}% (threshold: {threshold}%)"
    )

    send_email(subject, body)
    send_webhook(webhook_msg)
    create_notification(None, "visual_change",
                        f"{site_name} visual change: {diff_percent:.1f}%")


def notify_ssl_issue(site_name, url, expiry=None):
    """Send notifications for SSL issues."""
    subject = f"SSL ALERT: {site_name}"
    expiry_str = f"Expires: {expiry}" if expiry else "Certificate invalid"
    body = f"""
    <div style="font-family: sans-serif; max-width: 600px;">
        <h2 style="color: #f59e0b;">SSL Certificate Issue</h2>
        <p><strong>{site_name}</strong> ({url})</p>
        <p><strong>{expiry_str}</strong></p>
        <p><strong>Time:</strong> {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}</p>
        <hr>
        <p style="color: #666; font-size: 12px;">SiteUpXR Monitoring System</p>
    </div>
    """
    webhook_msg = f"🟠 **SSL ALERT: {site_name}**\n{url}\n{expiry_str}"

    send_email(subject, body)
    send_webhook(webhook_msg)
    create_notification(None, "ssl_issue", f"{site_name} SSL: {expiry_str}")
