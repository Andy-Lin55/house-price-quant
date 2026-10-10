# 房价模型数据接入约定（2026-10-10）

本文件供接入与模型工作共同参考，不要求当前采集器为了适配而改动已有原始文件。
主库 house.db 继续由采集工作流维护；本次官方补充库为 supplement_20261010.db。

## 成交事实：必须保留

一行一笔可核验成交，唯一键优先平台交易ID；保留 city、source、source_record_id、community_id、community_name、address_raw、signed_date、total_price_wan、unit_price_yuan_sqm、area_sqm、layout、floor、orientation、build_year、elevator、published_at、retrieved_at、source_url、raw_file、price_visibility_status。未披露真实价格或仅给价格范围应显式标记，不填范围中点冒充成交。

总价/面积与单价核对，单位统一。交易日、平台展示日、抓取日是不同字段。历史首次挂牌和末次挂牌只有可信关联时才写入；不要用匿名标题/面积近似匹配宣布同套房成交。关联置信度、人工核验状态和冲突记录另外保存。平台记录对全市场并非随机抽样，要报告两城、区、社区、月份及产品的覆盖度。

## 社区、房屋与坐标

建立社区主表：city、community_id、source_id、canonical_name、aliases、district、bizcircle、longitude、latitude、coordinate_system、geocode_source、geocode_precision、verified_at。北京上海名称不可跨城匹配；同名社区、期数和不同楼栋保留区别。GCJ-02、BD-09与WGS84必须区分，不能混算地铁/学校/地块距离。房屋实体主键与平台挂牌ID分开。

## 挂牌和租赁

保留每次不可变快照：snapshot_at、listing_id、社区与房屋字段、报价、面积、卧室、整租/合租、朝向楼层、首次挂牌日（来源证据）、关注/带看、原文链接。同日更新保留批次，避免文件覆盖后数据库残留但无原文。下架只标识不再可见，未经成交证据不能标成售出。

租售收益率先筛整租，再匹配同社区、面积段、卧室和相近房屋品质，展示配对条数、估计区间和匹配距离。每板块仅一套租房/一套售房不能生成有效价值因子。 gross = 12 × 月租 / 可成交价；净收益另外扣空置、维修、物业等。价格范围与公寓招租项目另列，不与单套住宅直接合并。

## 官方补充库

city_annual：city × year × metric × vintage。原始公报发布日已核验，次日available_at可见。
district_fundamentals：city × district × year × metric × vintage。经济开发区和全市合计分别标记 geo_scope；北京GDP区合计不等于全市。当前年鉴是修订版本，其历史发布版本未回补，不能自动用于当年的回测。
price_index_70city：month × city。环比、同比、定基、年内平均指数分开。当前只复核2025-06全表，其余月份标识待核验。
planning_events：一行一条计划/进度/运营事件。年度清单“建成”是计划状态；actual_date、首次公告日和地理范围尚缺时不能制作已运营距离或历史惊喜因子。
land_quality/land_monthly：住宅相关、混合用途、估算面积及部分样本均显式标记；保守可见日期为本次采集日。可用于当前研究，不声称历史当时可见。

## 模型验证门槛

1. 先训练成交价格基准，以城市时间、板块、小区及物理特征解释可成交价格；价格区间用独立留出样本校准。
2. 质量调整指数建立在实际成交上。Repeat-Sales只有可信同一房屋两次实际成交才成立。
3. Alpha预测目标为未来12/36个月质量调整实际成交收益减同城、相近价位和产品基准，基准排除目标社区。未来标签未成熟不能进入测试。
4. 所有特征按available_at进行as-of连接；时间滚动、重叠标签隔离、空间/社区留出，报告分城市与产品误差。
5. 只在居住硬约束通过后做5/10年净现金流比较。成交折价若已体现于实际买入价，不再重复加作收益。

本文件是本次研究的接口建议。缺字段应标记缺失，不填造数值；未验证的相关性不当作因果归因或投资Alpha。
