"""Add confirmable recommendation proposals and in-app daily controls."""

import hashlib


VERSION = "0014"
NAME = "recommendation_workflow"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE user_recommendation_preferences
  ADD COLUMN IF NOT EXISTS pending_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE notification_preferences
  ADD COLUMN IF NOT EXISTS daily_recommendations_enabled BOOLEAN NOT NULL DEFAULT TRUE;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
