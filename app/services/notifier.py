"""周报外部推送模块（支持企业微信/飞书/Slack 通用 Webhook 与 SMTP 邮件附件发送）."""
from email.message import EmailMessage
import logging
from pathlib import Path
import smtplib
import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def send_webhook_notification(
    report_code: str,
    markdown_text: str,
    webhook_url: str | None = None,
) -> dict:
    """向配置的企业微信/飞书/通用 Webhook 地址推送周报摘要.

    若未配置真实 URL，自动以 dry_run 模式返回演练成功结果，方便本地与面试离线演示。
    """
    settings = get_settings()
    target_url = (webhook_url or settings.WEBHOOK_URL or "").strip()
    if not target_url:
        return {
            "channel": "webhook",
            "status": "dry_run_skipped",
            "detail": "未配置 WEBHOOK_URL，已完成本地演练校验（未发起外部网络请求）",
        }

    # 兼容企业微信 markdown / 通用 JSON Webhook 结构
    payload = {
        "msgtype": "markdown",
        "report_code": report_code,
        "markdown": {
            "content": markdown_text[:3800],
        },
        "text": f"【自动运营周报】{report_code} 已生成，请查收。",
    }
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(target_url, json=payload)
            resp.raise_for_status()
        return {
            "channel": "webhook",
            "status": "sent",
            "http_status": resp.status_code,
            "detail": "Webhook 推送成功",
        }
    except httpx.HTTPError as exc:
        logger.warning("Webhook 推送失败: %s", exc)
        return {
            "channel": "webhook",
            "status": "failed",
            "detail": f"Webhook 请求异常: {exc}",
        }


def send_email_notification(
    subject: str,
    markdown_text: str,
    pdf_path: str | None = None,
) -> dict:
    """通过 SMTP 发送周报正文及 PDF 附件."""
    settings = get_settings()
    if not settings.SMTP_HOST or not settings.SMTP_TO_EMAILS:
        return {
            "channel": "email",
            "status": "dry_run_skipped",
            "detail": "未配置 SMTP_HOST 或收件人列表 SMTP_TO_EMAILS，已跳过邮件发送",
        }

    recipients = [addr.strip() for addr in settings.SMTP_TO_EMAILS.split(",") if addr.strip()]
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.SMTP_USER or "noreply@ops-analytics.local"
    msg["To"] = ", ".join(recipients)
    msg.set_content(markdown_text)

    if pdf_path and Path(pdf_path).exists():
        pdf_bytes = Path(pdf_path).read_bytes()
        msg.add_attachment(
            pdf_bytes,
            maintype="application",
            subtype="pdf",
            filename=Path(pdf_path).name,
        )

    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
            server.ehlo()
            if settings.SMTP_PORT in (587, 2525):
                server.starttls()
            if settings.SMTP_USER and settings.SMTP_PASSWORD:
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            server.send_message(msg)
        return {
            "channel": "email",
            "status": "sent",
            "recipients": recipients,
            "detail": "邮件发送成功",
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("SMTP 邮件发送失败: %s", exc)
        return {
            "channel": "email",
            "status": "failed",
            "detail": f"SMTP 发送异常: {exc}",
        }
