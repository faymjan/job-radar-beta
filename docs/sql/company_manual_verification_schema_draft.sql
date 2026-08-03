-- DRAFT ONLY. Do not register or apply without a separately approved migration.
-- PostgreSQL design for normalized manual company verification evidence.

CREATE TABLE manual_verification_write_batches (
  batch_id TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('PREPARED','VALIDATING','COMMITTED','ROLLED_BACK','FAILED')),
  restore_point_name TEXT NOT NULL,
  backup_reference TEXT NOT NULL,
  review_count INTEGER NOT NULL DEFAULT 0 CHECK (review_count >= 0),
  candidate_count INTEGER NOT NULL DEFAULT 0 CHECK (candidate_count >= 0),
  assignment_count INTEGER NOT NULL DEFAULT 0 CHECK (assignment_count >= 0),
  jobs_before INTEGER NOT NULL DEFAULT 0 CHECK (jobs_before >= 0),
  raw_source_records_before INTEGER NOT NULL DEFAULT 0 CHECK (raw_source_records_before >= 0),
  openings_before INTEGER NOT NULL DEFAULT 0 CHECK (openings_before >= 0),
  approved_by TEXT NOT NULL,
  approved_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  committed_at TIMESTAMPTZ,
  rolled_back_at TIMESTAMPTZ
);

CREATE TABLE manual_company_verification_reviews (
  review_id TEXT PRIMARY KEY,
  write_batch_id TEXT REFERENCES manual_verification_write_batches(batch_id),
  verification_url TEXT NOT NULL,
  current_error_name TEXT NOT NULL,
  source_id TEXT NOT NULL,
  user_note_raw TEXT NOT NULL,
  user_note_sha256 TEXT NOT NULL,
  review_status TEXT NOT NULL CHECK (review_status IN (
    'PENDING_USER_NOTE','LINK_INVALID','UNABLE_TO_CONFIRM',
    'STRUCTURED_SINGLE_COMPANY','STRUCTURED_MULTIPLE_COMPANIES',
    'MANUAL_REVIEW_REQUIRED','APPROVED','REJECTED'
  )),
  confidence NUMERIC NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  needs_manual_review BOOLEAN NOT NULL DEFAULT TRUE,
  input_row_number INTEGER NOT NULL CHECK (input_row_number > 0),
  rule_version TEXT NOT NULL,
  imported_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  approved_by TEXT,
  approved_at TIMESTAMPTZ,
  UNIQUE(verification_url),
  UNIQUE(user_note_sha256, verification_url)
);
CREATE INDEX manual_company_verification_reviews_status_idx
  ON manual_company_verification_reviews(review_status,needs_manual_review,imported_at DESC);
CREATE TABLE manual_verification_current_employers (
  review_id TEXT NOT NULL REFERENCES manual_company_verification_reviews(review_id) ON DELETE RESTRICT,
  current_employer_entity_id TEXT NOT NULL REFERENCES employer_entities(employer_id),
  PRIMARY KEY(review_id,current_employer_entity_id)
);
CREATE INDEX manual_verification_current_employers_entity_idx
  ON manual_verification_current_employers(current_employer_entity_id,review_id);

CREATE TABLE manual_verification_company_candidates (
  candidate_id TEXT PRIMARY KEY,
  review_id TEXT NOT NULL REFERENCES manual_company_verification_reviews(review_id) ON DELETE RESTRICT,
  candidate_ordinal INTEGER NOT NULL CHECK (candidate_ordinal > 0),
  confirmed_company_name TEXT NOT NULL,
  legal_entity_name TEXT,
  brand_name TEXT,
  enterprise_nature TEXT,
  -- May hold a deterministic proposed id before the approved entity is created.
  suggested_employer_entity_id TEXT,
  suggested_entity_action TEXT NOT NULL CHECK (suggested_entity_action IN (
    'REUSE_EXISTING_ENTITY','CREATE_NEW_ENTITY','SPLIT_POLLUTED_ENTITY',
    'KEEP_NAME_PENDING','NO_ACTION_LINK_INVALID','MANUAL_REVIEW_REQUIRED'
  )),
  entity_resolution_action TEXT NOT NULL CHECK (entity_resolution_action IN (
    'REUSE_EXISTING_ENTITY','CREATE_NEW_ENTITY','MANUAL_REVIEW_REQUIRED'
  )),
  confidence NUMERIC NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  candidate_status TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (candidate_status IN (
    'PROPOSED','APPROVED','REJECTED','SUPERSEDED'
  )),
  approved_employer_entity_id TEXT REFERENCES employer_entities(employer_id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(review_id,candidate_ordinal)
);
CREATE INDEX manual_verification_candidates_name_idx
  ON manual_verification_company_candidates(confirmed_company_name,candidate_status);
CREATE INDEX manual_verification_candidates_entity_idx
  ON manual_verification_company_candidates(suggested_employer_entity_id,candidate_status);

CREATE TABLE manual_verification_evidence (
  evidence_id TEXT PRIMARY KEY,
  review_id TEXT NOT NULL REFERENCES manual_company_verification_reviews(review_id) ON DELETE RESTRICT,
  candidate_id TEXT REFERENCES manual_verification_company_candidates(candidate_id) ON DELETE RESTRICT,
  evidence_field TEXT NOT NULL CHECK (evidence_field IN (
    'CONFIRMED_COMPANY_NAME','LEGAL_ENTITY_NAME','BRAND_NAME','ENTERPRISE_NATURE',
    'JOB_ASSIGNMENT','LINK_STATUS'
  )),
  evidence_type TEXT NOT NULL,
  evidence_quote TEXT NOT NULL,
  evidence_location TEXT NOT NULL,
  evidence_url TEXT NOT NULL,
  confidence NUMERIC NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  verification_status TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (verification_status IN (
    'PROPOSED','APPROVED','REJECTED'
  )),
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX manual_verification_evidence_review_idx
  ON manual_verification_evidence(review_id,candidate_id,evidence_field);

CREATE TABLE manual_verification_job_assignments (
  assignment_id TEXT PRIMARY KEY,
  review_id TEXT NOT NULL REFERENCES manual_company_verification_reviews(review_id) ON DELETE RESTRICT,
  candidate_id TEXT REFERENCES manual_verification_company_candidates(candidate_id) ON DELETE RESTRICT,
  source_id TEXT NOT NULL,
  source_record_id TEXT,
  raw_record_id TEXT REFERENCES raw_job_source_record(raw_record_id),
  fusion_canonical_job_id TEXT REFERENCES fusion_canonical_jobs(canonical_job_id),
  canonical_job_id TEXT REFERENCES jobs(job_id),
  root_job_id TEXT REFERENCES jobs(job_id),
  job_title TEXT NOT NULL,
  assignment_basis TEXT NOT NULL,
  confidence NUMERIC NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  assignment_status TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (assignment_status IN (
    'PROPOSED','APPROVED','REJECTED','UNRESOLVED'
  )),
  approved_employer_entity_id TEXT REFERENCES employer_entities(employer_id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CHECK (source_record_id IS NOT NULL OR raw_record_id IS NOT NULL
         OR fusion_canonical_job_id IS NOT NULL OR canonical_job_id IS NOT NULL)
);
CREATE UNIQUE INDEX manual_verification_assignment_unique_idx
  ON manual_verification_job_assignments(
    review_id,COALESCE(candidate_id,''),source_id,COALESCE(source_record_id,''),
    COALESCE(raw_record_id,''),COALESCE(fusion_canonical_job_id,''),
    COALESCE(canonical_job_id,''),COALESCE(job_title,'')
  );
CREATE INDEX manual_verification_assignment_source_idx
  ON manual_verification_job_assignments(source_id,source_record_id,assignment_status);
CREATE INDEX manual_verification_assignment_job_idx
  ON manual_verification_job_assignments(canonical_job_id,root_job_id,assignment_status);

CREATE TABLE manual_verification_conflicts (
  review_id TEXT NOT NULL REFERENCES manual_company_verification_reviews(review_id) ON DELETE RESTRICT,
  conflict_code TEXT NOT NULL,
  conflict_detail TEXT,
  resolved_at TIMESTAMPTZ,
  resolved_by TEXT,
  resolution TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(review_id,conflict_code)
);
CREATE INDEX manual_verification_conflicts_open_idx
  ON manual_verification_conflicts(conflict_code,created_at DESC)
  WHERE resolved_at IS NULL;

-- Append-only history preserves the polluted entity and every approved mapping change.
CREATE TABLE manual_verification_mapping_history (
  history_id TEXT PRIMARY KEY,
  batch_id TEXT NOT NULL REFERENCES manual_verification_write_batches(batch_id),
  review_id TEXT NOT NULL REFERENCES manual_company_verification_reviews(review_id),
  object_type TEXT NOT NULL CHECK (object_type IN ('EMPLOYER','SOURCE_RECORD','CANONICAL_JOB','ROOT_JOB')),
  object_id TEXT NOT NULL,
  previous_employer_entity_id TEXT REFERENCES employer_entities(employer_id),
  approved_employer_entity_id TEXT NOT NULL REFERENCES employer_entities(employer_id),
  evidence_id TEXT NOT NULL REFERENCES manual_verification_evidence(evidence_id),
  changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  changed_by TEXT NOT NULL,
  UNIQUE(batch_id,object_type,object_id)
);
CREATE INDEX manual_verification_mapping_history_review_idx
  ON manual_verification_mapping_history(review_id,changed_at DESC);
