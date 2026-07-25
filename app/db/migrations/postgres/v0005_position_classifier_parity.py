"""Make PostgreSQL position classification match opening_normalization.py."""

import hashlib


VERSION = "0005"
NAME = "position_classifier_python_parity"
IS_DESTRUCTIVE = False


_PRIMARY = (
    "经理实习生|工程师|经理|管培生|培训生|研究员|分析师|设计师|"
    "顾问|专员|助理|教师|老师|教员|教练|职员|人员|实习生|博士后|会计|律师|"
    "研究岗|投研岗|管理岗|技术岗|业务岗|财务岗|审计岗|法务岗|采购岗|行政岗|市场岗|"
    "岗位|职位|运营官|绽放生|检测师|管理员|辅助员|督导|协调员"
)
_GENERIC = "管理|事务|运维|协调|设计|开发|验证|方向"


_SQL_TEMPLATE = r"""
CREATE OR REPLACE FUNCTION jobradar_clean_position(value TEXT)
RETURNS TEXT
LANGUAGE SQL
IMMUTABLE
PARALLEL SAFE
AS $function$
  SELECT btrim(
           btrim(
             regexp_replace(
               regexp_replace(
                 btrim(COALESCE(value, '')),
                 '^(招聘岗位|岗位|职位|招聘方向|方向)[[:space:]]*[:：][[:space:]]*',
                 ''),
               '[[:space:]]+', ' ', 'g'),
             '·•▪▫-— '),
           ',，、;；')
$function$;

CREATE OR REPLACE FUNCTION jobradar_balanced_brackets(value TEXT)
RETURNS INTEGER
LANGUAGE plpgsql
IMMUTABLE
PARALLEL SAFE
AS $function$
DECLARE
  stack TEXT := '';
  character TEXT;
  expected TEXT;
  index_value INTEGER;
BEGIN
  FOR index_value IN 1..char_length(COALESCE(value, '')) LOOP
    character := substr(value, index_value, 1);
    expected := CASE character
      WHEN '(' THEN ')' WHEN '（' THEN '）'
      WHEN '[' THEN ']' WHEN '【' THEN '】'
      ELSE NULL END;
    IF expected IS NOT NULL THEN
      stack := stack || expected;
    ELSIF character IN (')', '）', ']', '】') THEN
      IF stack = '' OR right(stack, 1) <> character THEN
        RETURN 0;
      END IF;
      stack := left(stack, char_length(stack) - 1);
    END IF;
  END LOOP;
  RETURN CASE WHEN stack = '' THEN 1 ELSE 0 END;
END
$function$;

CREATE OR REPLACE FUNCTION is_single_position(value TEXT)
RETURNS INTEGER
LANGUAGE plpgsql
IMMUTABLE
PARALLEL SAFE
AS $function$
DECLARE
  text_value TEXT := jobradar_clean_position(value);
  outside TEXT;
  primary_count INTEGER;
  generic_count INTEGER;
  spaced TEXT[];
  category_count INTEGER;
BEGIN
  IF char_length(text_value) NOT BETWEEN 2 AND 80
     OR jobradar_balanced_brackets(text_value) = 0 THEN
    RETURN 0;
  END IF;
  IF text_value IN ('客服', '在线客服', '售后客服') THEN
    RETURN 1;
  END IF;
  IF text_value ~ '(\d+[[:space:]]*个|若干|多个|多类|各类).{0,18}(岗|岗位|职位)([（(][^）)]*[）)])?$'
     OR text_value ~ '(等|及其他|多个)(方向|岗位|职位|岗)([（(][^）)]*[）)])?$'
     OR text_value ~ '(岗位|职位)(合集|汇总|一览)$|未明确(招聘)?岗位' THEN
    RETURN 0;
  END IF;
  outside := btrim(regexp_replace(
    text_value, '[（(][^（）()]{0,80}[）)]', '', 'g'));
  IF outside ~ '[、,，;；|｜/\\\n]'
     OR char_length(outside) - char_length(replace(outside, '岗', '')) >= 2
     OR char_length(outside) - char_length(replace(outside, '类', '')) >= 2 THEN
    RETURN 0;
  END IF;
  spaced := regexp_split_to_array(outside, '[[:space:]]+');
  SELECT COUNT(*) INTO category_count
    FROM unnest(spaced) AS part
   WHERE part ~ '研发|技术|市场|销售|商务|运营|职能|产品|算法|财务|法务|采购|行政|供应链';
  IF cardinality(spaced) >= 3 AND category_count >= 2
     AND outside ~ '(方向|岗位|职位|岗)$' THEN
    RETURN 0;
  END IF;
  SELECT COUNT(*) INTO primary_count
    FROM regexp_matches(outside, '__PRIMARY__', 'g');
  IF primary_count > 0 THEN
    RETURN CASE WHEN primary_count = 1
      AND outside ~ '(__PRIMARY__)(岗)?$' THEN 1 ELSE 0 END;
  END IF;
  SELECT COUNT(*) INTO generic_count
    FROM regexp_matches(outside, '__GENERIC__', 'g');
  RETURN CASE WHEN generic_count = 1
    AND outside ~ '(__GENERIC__)(岗)?$' THEN 1 ELSE 0 END;
END
$function$;

CREATE OR REPLACE FUNCTION is_explicit_multi_position_scope(value TEXT)
RETURNS INTEGER
LANGUAGE plpgsql
IMMUTABLE
PARALLEL SAFE
AS $function$
DECLARE
  text_value TEXT := jobradar_clean_position(value);
  outside TEXT;
  primary_count INTEGER;
  generic_count INTEGER;
BEGIN
  IF is_single_position(value) = 1
     OR char_length(text_value) NOT BETWEEN 2 AND 80
     OR jobradar_balanced_brackets(text_value) = 0 THEN
    RETURN 0;
  END IF;
  IF text_value ~ '(\d+[[:space:]]*个|若干|多个|多类|各类).{0,18}(岗|岗位|职位)([（(][^）)]*[）)])?$'
     OR text_value ~ '(等|及其他|多个方向)(岗位|职位|岗)([（(][^）)]*[）)])?$'
     OR text_value ~ '(岗位|职位)(合集|汇总|一览)$|未明确(招聘)?岗位' THEN
    RETURN 0;
  END IF;
  outside := btrim(regexp_replace(
    text_value, '[（(][^（）()]{0,80}[）)]', '', 'g'));
  IF outside ~ '[、,，;；|｜/\\\n]' THEN
    RETURN 0;
  END IF;
  SELECT COUNT(*) INTO primary_count
    FROM regexp_matches(outside, '__PRIMARY__', 'g');
  IF primary_count > 0 THEN
    RETURN CASE WHEN primary_count = 1
      AND outside ~ '(__PRIMARY__)(岗)?$' THEN 1 ELSE 0 END;
  END IF;
  SELECT COUNT(*) INTO generic_count
    FROM regexp_matches(outside, '__GENERIC__', 'g');
  RETURN CASE WHEN generic_count = 1
    AND outside ~ '(__GENERIC__)(岗)?$' THEN 1 ELSE 0 END;
END
$function$;
"""


def sql():
    return (_SQL_TEMPLATE
            .replace("__PRIMARY__", _PRIMARY)
            .replace("__GENERIC__", _GENERIC)
            .strip() + "\n")


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
