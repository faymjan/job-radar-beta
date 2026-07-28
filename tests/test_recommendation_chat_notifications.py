# -*- coding: utf-8 -*-
"""VIP 对话偏好与 HTML 邮件提醒回归。"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_recommendation_alerts_")
DB_PATH = os.path.join(TMP, "recommendation_alerts_test.db")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
    "SQLITE_DATABASE_PATH": DB_PATH,
})
sys.path.insert(0, APP)

import auth
import notifications
import recommendation_chat
import store


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def main():
    try:
        store.init_db()
        parsed = recommendation_chat.parse("我想找杭州的产品经理，福利好一点，尽量少加班")
        check(parsed["filters"] == {"position": "产品经理", "location": "杭州"},
              "自然语言岗位与城市会转换为安全筛选条件")
        check(parsed["structured"]["benefits_priority"] and parsed["structured"]["avoid_overtime"],
              "福利和加班偏好进入持久化结构")
        check(parsed["confirmationRequired"] and parsed["proposal"]["changes"],
              "对话提取先形成待确认画像调整")

        password_hash, salt = auth.hash_password("VipAlert2026!")
        uid = store.create_user("vip-alert@example.test", "提醒测试", password_hash, salt,
                                membership_tier="vip")
        store.upsert_profile(uid, {
            "grad_year": 2027,
            "degree": "硕士",
            "intent_positions": ["产品经理"],
            "intent_cities": ["杭州"],
        })
        store.add_recommendation_message(uid, "user", "福利好、少加班")
        store.add_recommendation_message(uid, "assistant", parsed["assistant"])
        profile_before = store.get_profile(uid)
        store.save_recommendation_proposal(uid, "福利好、少加班", parsed["proposal"])
        check(store.get_recommendation_preferences(uid)["pendingProposal"] is not None
              and store.get_profile(uid) == profile_before,
              "确认前只保存提议，不覆盖正式画像")
        store.reject_recommendation_proposal(uid)
        check(store.get_recommendation_preferences(uid)["pendingProposal"] is None,
              "用户拒绝后清除提议并保持画像不变")
        messages = store.list_recommendation_messages(uid)
        check([item["role"] for item in messages] == ["user", "assistant"],
              "同一秒写入的对话仍按用户提问、AI 回复稳定排序")

        store.save_notification_preferences(uid, True, "daily", 75)
        store.save_recommendation_mode(uid, "AI_DISCOVERY")
        original_search = notifications.scoring.search_vip_recommendations
        notifications.scoring.search_vip_recommendations = lambda *_args, **_kwargs: ([{
            "job": {
                "job_id": "job-alert-1",
                "company": "示例科技",
                "position": "AI 产品经理",
                "location": "杭州",
                "salary_text": "",
                "deadline_status": "OPEN",
                "apply_url": "https://example.com/apply",
            },
            "match": {
                "overall_score": 86,
                "reasons": ["方向与画像一致"],
                "action_suggestion": "建议优先准备",
            },
        }], 1, 1, 20)
        first = notifications.prepare_vip_alerts()
        second = notifications.prepare_vip_alerts()
        notifications.scoring.search_vip_recommendations = original_search
        check(first["queued"] == 1 and second["queued"] == 0,
              "同一用户同一天只生成一封高匹配岗位提醒")

        c = store.conn()
        row = c.execute("SELECT payload_json FROM notification_queue WHERE user_id=?",
                        (uid,)).fetchone()
        c.close()
        digest = notifications.render_digest(json.loads(row["payload_json"]))
        check("<!doctype html>" in digest and "AI 产品经理" in digest
              and "未公开字段会明确标注" in digest,
              "邮件使用完整 HTML 排版并诚实说明未公开字段")
        print("== VIP 对话与邮件提醒回归全部通过 ==")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
