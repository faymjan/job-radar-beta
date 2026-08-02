"""Deterministic public job-location vocabulary and filter expansion."""

from __future__ import annotations

import re


# Keep this vocabulary in sync with the public location picker.  A province is
# represented by its listed cities in the derived index, while the province
# label itself remains a searchable term for rows that contain it verbatim.
LOCATION_GROUPS = (
    ("北京市", ("北京",)),
    ("天津市", ("天津",)),
    ("上海市", ("上海",)),
    ("重庆市", ("重庆",)),
    ("河北省", ("石家庄", "唐山", "秦皇岛", "保定", "廊坊", "沧州", "邯郸", "张家口")),
    ("山西省", ("太原", "大同", "长治", "晋城", "晋中", "临汾", "运城")),
    ("内蒙古自治区", ("呼和浩特", "包头", "鄂尔多斯", "赤峰", "通辽")),
    ("辽宁省", ("沈阳", "大连", "鞍山", "抚顺", "锦州", "营口", "盘锦")),
    ("吉林省", ("长春", "吉林", "四平", "延边")),
    ("黑龙江省", ("哈尔滨", "齐齐哈尔", "大庆", "牡丹江", "佳木斯")),
    ("江苏省", ("南京", "苏州", "无锡", "常州", "南通", "扬州", "徐州", "盐城", "镇江", "泰州")),
    ("浙江省", ("杭州", "宁波", "温州", "嘉兴", "绍兴", "金华", "台州", "湖州", "舟山")),
    ("安徽省", ("合肥", "芜湖", "蚌埠", "滁州", "马鞍山", "安庆", "阜阳")),
    ("福建省", ("福州", "厦门", "泉州", "漳州", "莆田", "宁德")),
    ("江西省", ("南昌", "赣州", "九江", "上饶", "宜春")),
    ("山东省", ("济南", "青岛", "烟台", "潍坊", "威海", "淄博", "济宁", "临沂")),
    ("河南省", ("郑州", "洛阳", "开封", "新乡", "许昌", "南阳", "商丘")),
    ("湖北省", ("武汉", "宜昌", "襄阳", "荆州", "十堰", "鄂州")),
    ("湖南省", ("长沙", "株洲", "湘潭", "衡阳", "岳阳", "常德", "郴州")),
    ("广东省", ("广州", "深圳", "珠海", "佛山", "东莞", "惠州", "中山", "汕头", "江门")),
    ("广西壮族自治区", ("南宁", "柳州", "桂林", "北海", "玉林")),
    ("海南省", ("海口", "三亚", "儋州")),
    ("四川省", ("成都", "绵阳", "德阳", "宜宾", "乐山", "南充")),
    ("贵州省", ("贵阳", "遵义", "六盘水", "毕节")),
    ("云南省", ("昆明", "大理", "丽江", "曲靖", "玉溪")),
    ("西藏自治区", ("拉萨", "日喀则")),
    ("陕西省", ("西安", "咸阳", "宝鸡", "榆林", "渭南")),
    ("甘肃省", ("兰州", "天水", "嘉峪关", "酒泉")),
    ("青海省", ("西宁", "海东")),
    ("宁夏回族自治区", ("银川", "吴忠", "中卫")),
    ("新疆维吾尔自治区", ("乌鲁木齐", "克拉玛依", "喀什", "伊犁")),
    ("香港特别行政区", ("中国香港",)),
    ("澳门特别行政区", ("中国澳门",)),
    ("台湾省", ("中国台湾", "台北", "新竹", "高雄")),
    ("海外", ("新加坡", "东京", "首尔", "伦敦", "纽约", "旧金山", "悉尼", "多伦多")),
)

_SPLIT = re.compile(r"[,，、;；|｜]+")
_GROUP_BY_PROVINCE = {province: cities for province, cities in LOCATION_GROUPS}
_PROVINCE_ALIASES = {
    province.removesuffix("省"): province
    for province, _ in LOCATION_GROUPS if province.endswith("省")
}
_PROVINCE_ALIASES.update({
    province.removesuffix("市"): province
    for province, _ in LOCATION_GROUPS if province.endswith("市")
})
_PROVINCE_ALIASES.update({
    province.removesuffix("自治区"): province
    for province, _ in LOCATION_GROUPS if province.endswith("自治区")
})
_CITY_NAMES = frozenset(city for _, cities in LOCATION_GROUPS for city in cities)
_CITY_ALIASES = {
    city + "市": city
    for city in _CITY_NAMES
    if city and not city.endswith(("市", "县", "区"))
}
_CITY_ALIASES.update({
    city + "地区": city
    for city in _CITY_NAMES
    if city and not city.endswith(("市", "县", "区"))
})


def _dictionary_pairs():
    pairs = set()
    for province, cities in LOCATION_GROUPS:
        province_aliases = {province}
        canonical = province
        if canonical:
            for alias in (
                canonical.removesuffix("省"),
                canonical.removesuffix("市"),
                canonical.removesuffix("自治区"),
            ):
                if alias and alias not in _CITY_NAMES:
                    province_aliases.add(alias)
        for term in province_aliases:
            for city in cities:
                pairs.add((term, city))
        for city in cities:
            pairs.add((city, city))
    for term in ("全国", "远程", "remote"):
        pairs.add((term, term))
    return tuple(sorted(pairs, key=lambda value: (value[0], value[1])))


LOCATION_DICTIONARY_PAIRS = _dictionary_pairs()
LOCATION_DICTIONARY_TERMS = frozenset(term for term, _ in LOCATION_DICTIONARY_PAIRS)


def split_location_filter(value) -> tuple[str, ...]:
    return tuple(part.strip() for part in _SPLIT.split(str(value or "")) if part.strip())


def expand_location_filter(value) -> tuple[str, ...]:
    """Expand province selections while preserving OR semantics for cities."""
    terms = []
    for part in split_location_filter(value):
        part = part.strip()
        province = part if part in _GROUP_BY_PROVINCE else None
        if province is None and part in _CITY_ALIASES:
            terms.append(_CITY_ALIASES[part])
            continue
        if province is None and part not in _CITY_NAMES:
            province = _PROVINCE_ALIASES.get(part)
        if province:
            terms.append(province)
            alias = province.removesuffix("省").removesuffix("市").removesuffix("自治区")
            if alias:
                terms.append(alias)
            terms.extend(_GROUP_BY_PROVINCE[province])
        else:
            terms.append(part)
    return tuple(dict.fromkeys(term for term in terms if term))


def all_terms_are_indexed(terms) -> bool:
    return bool(terms) and all(term in LOCATION_DICTIONARY_TERMS for term in terms)
