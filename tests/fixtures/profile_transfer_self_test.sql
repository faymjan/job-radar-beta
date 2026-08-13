-- Isolated PostgreSQL fixture for scripts/transfer_user_profile.py self-test.
INSERT INTO users(
  user_id,email,display_name,role,membership_tier,membership_expires_at,
  account_status,pwd_hash,pwd_salt,created_at,deleted_at
) VALUES (
  'production-like-user-id','faymeg@qq.com','Faymeg Production-like',
  'superadmin','vip',NULL,'active','self-test-password-hash',
  'self-test-password-salt','2026-08-01T00:00:00Z',NULL
);

INSERT INTO users(
  user_id,email,display_name,role,membership_tier,membership_expires_at,
  account_status,pwd_hash,pwd_salt,created_at,deleted_at
) VALUES (
  'unrelated-user-id','other@example.test','Unrelated User',
  'user','free',NULL,'active','other-password-hash',
  'other-password-salt','2026-08-01T00:00:00Z',NULL
);

INSERT INTO user_profiles(
  user_id,profile_version,preference_version,grad_year,degree,experiences,
  languages,intent_positions,intent_industries,intent_cities,
  excluded_positions,pref_weights,graduation_status,
  graduation_date_confidence,updated_at,value_priorities
) VALUES (
  'production-like-user-id',3,4,2026,'本科','["existing"]','{}',
  '["existing role"]','[]','["北京"]','[]','{}','GRADUATED',1,
  '2026-08-01T00:00:00Z',NULL
),(
  'unrelated-user-id',7,8,2025,'本科','["unrelated"]','{}',
  '["unrelated role"]','[]','["广州"]','[]','{}','GRADUATED',1,
  '2026-08-01T00:00:00Z',NULL
);
