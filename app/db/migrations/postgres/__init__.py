"""PostgreSQL migrations in execution order."""

MIGRATIONS = (
    "v0001_initial",
    "v0002_runtime_compat",
    "v0003_sqlite_import_ledger",
    "v0004_long_text_unique_keys",
    "v0005_position_classifier_parity",
    "v0006_source_record_current_identity",
    "v0007_company_key_parity",
    "v0009_position_classification_cache",
    "v0010_company_public_quality",
    "v0011_beta_readiness_contract",
    "v0012_graduate_eligibility_v2",
    "v0013_profile_productization",
    "v0014_recommendation_workflow",
    "v0015_company_public_summaries",
    "v0016_recommendation_personality_phase1",
    "v0017_company_public_tiers",
    "v0018_source_monitoring_pipeline",
    "v0019_company_profile_evidence",
    "v0020_foreign_enterprise_vip_access",
    "v0021_source_monitoring_integrity",
)
