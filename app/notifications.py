# -*- coding: utf-8 -*-
"""Evidence-safe HTML email alerts for high-fit VIP jobs."""
import datetime
import html
import json
import os
import secrets
import smtplib
import urllib.parse
from email.message import EmailMessage

import config
import scoring
import store


def _job_payload(item):
    job, match = item["job"], item["match"]
    return {
        "jobId": job.get("job_id"),
        "company": job.get("company") or "",
        "position": job.get("position") or "",
        "location": job.get("location") or "",
        "salary": job.get("salary_text") or "",
        "deadline": job.get("deadline_at") or job.get("deadline_status") or "",
        "applyUrl": job.get("apply_url") or "",
        "score": int(match.get("overall_score") or 0),
        "reason": (match.get("reasons") or [""])[0],
        "action": match.get("action_suggestion") or "",
    }

def _outside_quiet_time(candidate, prefs):
    start = datetime.time.fromisoformat(prefs.get("quietStart") or "22:00")
    end = datetime.time.fromisoformat(prefs.get("quietEnd") or "08:00")
    local_time = candidate.timetz().replace(tzinfo=None)
    in_quiet = start <= local_time < end if start < end else (
        local_time >= start or local_time < end)
    if not in_quiet:
        return candidate
    end_candidate = candidate.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    if start >= end and local_time >= start:
        end_candidate += datetime.timedelta(days=1)
    return end_candidate


def prepare_vip_alerts(limit_per_user=5):
    """Queue one daily digest per active VIP; no SMTP call occurs here."""
    c = store.conn()
    users = [dict(row) for row in c.execute(
        "SELECT * FROM users WHERE account_status='active' ORDER BY user_id"
    ).fetchall()]
    c.close()
    queued = skipped = 0
    today = store.today_str()
    for user in users:
        if not store.is_vip_user(user) or not store.get_profile(user["user_id"]):
            skipped += 1
            continue
        # Exploration is browse-only until the user chooses a recommendation mode.
        if not store.get_recommendation_preferences(user["user_id"]).get("discoveryConfirmed"):
            skipped += 1
            continue
        prefs = store.get_notification_preferences(user["user_id"])
        if not prefs["emailEnabled"]:
            skipped += 1
            continue
        if prefs["frequency"] == "weekly" and datetime.date.fromisoformat(today).weekday() != 0:
            skipped += 1
            continue
        c = store.conn()
        already_queued = c.execute("""SELECT 1 FROM notification_queue
            WHERE user_id=? AND template_key='vip_job_digest' AND created_at LIKE ?
            LIMIT 1""", (user["user_id"], today + "%")).fetchone()
        c.close()
        if already_queued:
            skipped += 1
            continue
        ranked, _, _, _ = scoring.search_vip_recommendations(
            user["user_id"], page=1, page_size=20)
        selected = [
            _job_payload(item) for item in ranked
            if int(item["match"].get("overall_score") or 0) >= int(prefs["minScore"])
        ][:max(1, min(int(limit_per_user), 8))]
        if not selected:
            skipped += 1
            continue
        subject = f"所向有信 · {len(selected)} 个新匹配岗位值得你查看"
        if prefs["frequency"] == "instant":
            candidate = datetime.datetime.now(store.TZ)
        else:
            candidate = datetime.datetime.combine(
                datetime.date.fromisoformat(today), datetime.time(8, 30), tzinfo=store.TZ)
        available_at = _outside_quiet_time(candidate, prefs).strftime("%Y-%m-%dT%H:%M:%S+08:00")
        payload = {"displayName": user.get("display_name") or "你好", "jobs": selected,
                   "frequency": prefs["frequency"], "generatedAt": store.now_iso()}
        c = store.conn()
        try:
            c.execute("""INSERT INTO notification_queue(notification_id,user_id,channel,template_key,
                subject,payload_json,status,attempts,available_at,created_at)
                VALUES(?,?,?,?,?,?,'pending',0,?,?)""",
                ("nt_" + secrets.token_hex(12), user["user_id"], "email", "vip_job_digest",
                 subject, json.dumps(payload, ensure_ascii=False), available_at, store.now_iso()))
            c.commit(); queued += 1
        except Exception:
            skipped += 1
        finally:
            c.close()
    return {"queued": queued, "skipped": skipped}


def render_digest(payload):
    rows = []
    for job in payload.get("jobs", []):
        apply_url = html.escape(str(job.get("applyUrl") or ""), quote=True)
        detail_url = html.escape(
            config.DOMAIN + "/jobs-next/job/" + urllib.parse.quote(str(job.get("jobId") or ""), safe=""),
            quote=True,
        )
        official_action = (f'<a href="{apply_url}" style="display:inline-block;margin-left:8px;padding:10px 14px;'
                           'border:1px solid #d9d1dc;border-radius:9px;color:#6f4a76;'
                           'text-decoration:none;font-size:13px;font-weight:700">官网投递</a>'
                           if apply_url.startswith("https://") else "")
        location = html.escape(str(job.get("location") or "地点未公开"))
        salary = html.escape(str(job.get("salary") or "薪资未公开"))
        deadline = html.escape(str(job.get("deadline") or "截止时间未公开"))
        rows.append(f"""
        <article style="margin:0 0 13px;padding:19px;border:1px solid #e7dfe7;border-left:4px solid #c4664c;border-radius:13px;background:#fffefe">
          <div style="color:#746c79;font-size:12px;font-weight:650">{html.escape(str(job.get('company') or ''))}</div>
          <h2 style="margin:5px 0 11px;color:#292531;font-size:18px;line-height:1.45">{html.escape(str(job.get('position') or ''))}</h2>
          <div style="margin-bottom:11px">
            <span style="display:inline-block;margin:0 5px 5px 0;padding:4px 8px;border-radius:6px;background:#e5f2f0;color:#247967;font-size:12px">{location}</span>
            <span style="display:inline-block;margin:0 5px 5px 0;padding:4px 8px;border-radius:6px;background:#fbece6;color:#b85e46;font-size:12px">{salary}</span>
            <span style="display:inline-block;margin:0 5px 5px 0;padding:4px 8px;border-radius:6px;background:#fff1d8;color:#986319;font-size:12px">{deadline}</span>
          </div>
          <div style="display:inline-block;padding:5px 9px;border-radius:8px;background:#f2eaf3;color:#714c78;font-size:22px;font-weight:800">{int(job.get('score') or 0)}<small style="font-size:12px"> 分匹配</small></div>
          <p style="margin:11px 0 0;color:#5f5966;font-size:13px;line-height:1.65">{html.escape(str(job.get('reason') or job.get('action') or ''))}</p>
          <div style="margin-top:15px">
            <a href="{detail_url}" style="display:inline-block;padding:10px 14px;border-radius:9px;background:#714c78;color:#fff;text-decoration:none;font-size:13px;font-weight:700">查看匹配详情</a>{official_action}
          </div>
        </article>""")
    name = html.escape(str(payload.get("displayName") or "你好"))
    return f"""<!doctype html><html><body style="margin:0;background:#f8f6f3;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC',sans-serif;color:#292531">
      <main style="max-width:680px;margin:auto;padding:28px 18px">
        <header style="padding:25px;border:1px solid #eadfea;border-radius:17px;background:linear-gradient(135deg,#f2eaf3,#e5f2f3 58%,#fff1d8)">
          <div style="color:#714c78;font-size:12px;font-weight:800;letter-spacing:.12em">所向有信 · VIP 精选</div>
          <h1 style="margin:8px 0 4px;font-size:25px">{name}，今天有新的岗位值得查看</h1>
          <p style="margin:0;color:#625b69;font-size:13px;line-height:1.7">只推送仍可投递、达到你设置阈值的真实具体岗位；未公开字段会明确标注，不用内部来源信息打扰阅读。</p>
        </header>
        <section style="padding:18px 0">{''.join(rows)}</section>
        <footer style="padding:8px;color:#89818e;font-size:11px;line-height:1.7">
          匹配分是岗位适配估计，不是录用概率。你可以在个人中心调整提醒频率、匹配阈值或关闭邮件。
        </footer>
      </main></body></html>"""


def send_pending(limit=20, now=None):
    required = ("SMTP_HOST", "SMTP_FROM")
    if any(not os.environ.get(name) for name in required):
        return {"mode": "unavailable", "sent": 0, "failed": 0,
                "reason": "smtp_not_configured"}
    now = now or store.now_iso()
    c = store.conn()
    rows = c.execute("""SELECT n.*,u.email FROM notification_queue n JOIN users u ON u.user_id=n.user_id
        WHERE n.status='pending' AND n.available_at<=? ORDER BY n.available_at LIMIT ?""",
        (now, max(1, min(int(limit), 100)))).fetchall()
    c.close()
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    username = os.environ.get("SMTP_USER", "")
    password = os.environ.get("SMTP_PASSWORD", "")
    use_ssl = os.environ.get("SMTP_SSL", "0") == "1"
    sent = failed = 0
    for row in rows:
        message = EmailMessage()
        message["Subject"] = row["subject"]
        message["From"] = os.environ["SMTP_FROM"]
        message["To"] = row["email"]
        payload = json.loads(row["payload_json"] or "{}")
        message.set_content("你的所向有信 VIP 岗位提醒已生成，请使用支持 HTML 的邮件客户端查看。")
        message.add_alternative(render_digest(payload), subtype="html")
        try:
            client = smtplib.SMTP_SSL(host, port, timeout=15) if use_ssl else smtplib.SMTP(host, port, timeout=15)
            with client:
                if not use_ssl:
                    client.starttls()
                if username:
                    client.login(username, password)
                client.send_message(message)
            c = store.conn()
            c.execute("""UPDATE notification_queue SET status='sent',attempts=attempts+1,sent_at=?,
                last_error=NULL WHERE notification_id=?""", (store.now_iso(), row["notification_id"]))
            c.commit(); c.close(); sent += 1
        except Exception as exc:
            c = store.conn()
            c.execute("""UPDATE notification_queue SET status=CASE WHEN attempts>=2 THEN 'failed' ELSE 'pending' END,
                attempts=attempts+1,last_error=? WHERE notification_id=?""",
                (str(exc)[:300], row["notification_id"]))
            c.commit(); c.close(); failed += 1
    return {"mode": "smtp", "sent": sent, "failed": failed}
