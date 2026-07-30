export interface LocationGroup { province: string; cities: string[] }

export const LOCATION_GROUPS: LocationGroup[] = [
  { province: '北京市', cities: ['北京'] },
  { province: '天津市', cities: ['天津'] },
  { province: '上海市', cities: ['上海'] },
  { province: '重庆市', cities: ['重庆'] },
  { province: '河北省', cities: ['石家庄', '唐山', '秦皇岛', '保定', '廊坊', '沧州', '邯郸', '张家口'] },
  { province: '山西省', cities: ['太原', '大同', '长治', '晋城', '晋中', '临汾', '运城'] },
  { province: '内蒙古自治区', cities: ['呼和浩特', '包头', '鄂尔多斯', '赤峰', '通辽'] },
  { province: '辽宁省', cities: ['沈阳', '大连', '鞍山', '抚顺', '锦州', '营口', '盘锦'] },
  { province: '吉林省', cities: ['长春', '吉林', '四平', '延边'] },
  { province: '黑龙江省', cities: ['哈尔滨', '齐齐哈尔', '大庆', '牡丹江', '佳木斯'] },
  { province: '江苏省', cities: ['南京', '苏州', '无锡', '常州', '南通', '扬州', '徐州', '盐城', '镇江', '泰州'] },
  { province: '浙江省', cities: ['杭州', '宁波', '温州', '嘉兴', '绍兴', '金华', '台州', '湖州', '舟山'] },
  { province: '安徽省', cities: ['合肥', '芜湖', '蚌埠', '滁州', '马鞍山', '安庆', '阜阳'] },
  { province: '福建省', cities: ['福州', '厦门', '泉州', '漳州', '莆田', '宁德'] },
  { province: '江西省', cities: ['南昌', '赣州', '九江', '上饶', '宜春'] },
  { province: '山东省', cities: ['济南', '青岛', '烟台', '潍坊', '威海', '淄博', '济宁', '临沂'] },
  { province: '河南省', cities: ['郑州', '洛阳', '开封', '新乡', '许昌', '南阳', '商丘'] },
  { province: '湖北省', cities: ['武汉', '宜昌', '襄阳', '荆州', '十堰', '鄂州'] },
  { province: '湖南省', cities: ['长沙', '株洲', '湘潭', '衡阳', '岳阳', '常德', '郴州'] },
  { province: '广东省', cities: ['广州', '深圳', '珠海', '佛山', '东莞', '惠州', '中山', '汕头', '江门'] },
  { province: '广西壮族自治区', cities: ['南宁', '柳州', '桂林', '北海', '玉林'] },
  { province: '海南省', cities: ['海口', '三亚', '儋州'] },
  { province: '四川省', cities: ['成都', '绵阳', '德阳', '宜宾', '乐山', '南充'] },
  { province: '贵州省', cities: ['贵阳', '遵义', '六盘水', '毕节'] },
  { province: '云南省', cities: ['昆明', '大理', '丽江', '曲靖', '玉溪'] },
  { province: '西藏自治区', cities: ['拉萨', '日喀则'] },
  { province: '陕西省', cities: ['西安', '咸阳', '宝鸡', '榆林', '渭南'] },
  { province: '甘肃省', cities: ['兰州', '天水', '嘉峪关', '酒泉'] },
  { province: '青海省', cities: ['西宁', '海东'] },
  { province: '宁夏回族自治区', cities: ['银川', '吴忠', '中卫'] },
  { province: '新疆维吾尔自治区', cities: ['乌鲁木齐', '克拉玛依', '喀什', '伊犁'] },
  { province: '香港特别行政区', cities: ['中国香港'] },
  { province: '澳门特别行政区', cities: ['中国澳门'] },
  { province: '台湾省', cities: ['中国台湾', '台北', '新竹', '高雄'] },
  { province: '海外', cities: ['新加坡', '东京', '首尔', '伦敦', '纽约', '旧金山', '悉尼', '多伦多'] },
]

export const splitLocations = (value?: string) => [...new Set(String(value || '')
  .split(/[,，、;；|｜]+|(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])/u)
  .map(item => item.trim().replace(/\s+/g, ' '))
  .filter(Boolean))]
