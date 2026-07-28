"""Add confirmed phase-one personality and value preferences to profiles."""

import hashlib


VERSION = "0016"
NAME = "recommendation_personality_phase1"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS communication_preference TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS work_style_preference TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS value_priorities TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS risk_appetite TEXT;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
