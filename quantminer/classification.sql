-- Business date and first observable date are distinct. All cutoffs are Shanghai EOD.
WITH profiles AS (
 SELECT * FROM etf_profiles
 WHERE as_of_date <= $day
 QUALIFY (NOT $observed OR
    (count(fetched_at) OVER (PARTITION BY as_of_date) = count(*) OVER (PARTITION BY as_of_date)
     AND max(timezone('Asia/Shanghai', fetched_at)::date) OVER (PARTITION BY as_of_date) <= $day))
), funds AS (
 SELECT * FROM profiles WHERE as_of_date=(SELECT max(as_of_date) FROM profiles)
), sectors AS (
 SELECT * FROM industry_members
 WHERE classification_system=$system AND as_of_date <= $day
 QUALIFY NOT $observed OR
    (count(fetched_at) OVER (PARTITION BY as_of_date) = count(*) OVER (PARTITION BY as_of_date)
     AND max(timezone('Asia/Shanghai', fetched_at)::date) OVER (PARTITION BY as_of_date) <= $day)
), industry AS (
 SELECT * FROM sectors WHERE as_of_date=(SELECT max(as_of_date) FROM sectors)
), prices AS (
 SELECT symbol,volume,fetched_at FROM daily_bars WHERE trade_date=$day
   AND (NOT $observed OR timezone('Asia/Shanghai',fetched_at)::date <= $day)
), base AS (
 SELECT coalesce(p.symbol,f.symbol) AS symbol, p.volume,p.fetched_at AS bar_seen,
   f.name AS profile_name, f.list_date, f.as_of_date AS profile_date,
   f.fetched_at AS profile_seen, f.classification_basis, f.investment_category,
   f.tracking_index_code, f.tracking_index_name, f.source_url, f.eligibility_status,
   split_part(f.classification_basis,':',2) AS subclass,
   CASE WHEN f.symbol IS NOT NULL THEN 'etf'
        WHEN regexp_matches(p.symbol,'^(60[0-9]{4}|688[0-9]{3})[.]SH$|^(00|30)[0-9]{4}[.]SZ$') THEN 'stock'
        WHEN regexp_matches(p.symbol,'^50[12][0-9]{3}[.]SH$|^16[0-9]{4}[.]SZ$') THEN 'lof_candidate'
        ELSE 'unknown' END AS kind
 FROM prices p FULL JOIN funds f USING(symbol)
 WHERE right(coalesce(p.symbol,f.symbol),3) IN ('.SH','.SZ')
), tagged AS (
 SELECT *,
   CASE WHEN kind='stock' THEN 'stock'
        WHEN kind<>'etf' THEN NULL
        WHEN investment_category='货币市场基金' OR subclass='05' THEN 'cash'
        WHEN investment_category='债券基金' OR subclass IN ('02','32','37') THEN 'bond'
        WHEN investment_category='股票基金' OR subclass IN ('01','03','08','09','31') THEN 'equity'
        WHEN regexp_matches(profile_name,'^(黄金|上海金|金)ETF') THEN 'gold'
        WHEN regexp_matches(profile_name,'^(豆粕|能源化工|有色)ETF') AND investment_category='其它基金' THEN 'commodity'
        WHEN tracking_index_name IN ('CAC40指数','中证香港证券投资主题指数','中证韩交所中韩半导体指数',
          '中证全球中国教育主题指数','恒生中国（香港上市）30指数','新交所新兴亚洲精选50指数') THEN 'equity'
        WHEN regexp_matches(profile_name,'恒生|纳指|纳斯达克|标普|日经|港股|中概|德国|巴西|沙特|美国50|香港科技|亚太精选|道琼斯|法国CAC|东南亚|印度|越南|韩国|日本|美股|全球股票|黄金股') THEN 'equity'
   END AS asset,
   CASE WHEN kind='stock' THEN 'mainland'
        WHEN kind='etf' AND regexp_matches(concat_ws(' ',tracking_index_name,profile_name),'沪港深|沪深港') THEN 'mixed_cn_hk'
        WHEN kind='etf' AND regexp_matches(tracking_index_name,'中国A股|恒生A股') THEN 'mainland'
        WHEN kind='etf' AND regexp_matches(profile_name,'港股通') THEN 'hk_connect'
        WHEN kind='etf' AND regexp_matches(profile_name,'恒生|港股|香港') THEN 'hk'
        WHEN kind='etf' AND regexp_matches(profile_name,'纳指|纳斯达克|标普|美国50|道琼斯|美股') THEN 'us_market'
        WHEN kind='etf' AND (subclass='33' OR regexp_matches(profile_name,'巴西|沙特|德国|日经|中概|亚太')) THEN 'cross_border'
   END AS region,
   CASE WHEN kind='etf' AND regexp_matches(profile_name,'转债') THEN 'convertible'
        WHEN kind='etf' AND regexp_matches(profile_name,'黄金股') THEN 'gold_equity'
        WHEN kind='etf' AND regexp_matches(profile_name,'红利') THEN 'dividend'
   END AS strategy_tag
 FROM base
)
SELECT $day AS trade_date,$observed AS observed_only,t.*,
       CASE WHEN kind='etf' AND asset IS NULL THEN 'unknown'
            WHEN kind='etf' AND (investment_category IN ('股票基金','债券基金','货币市场基金')
              OR subclass IN ('01','02','03','05','08','09','31','32','37')) THEN 'category_mapping'
            WHEN kind='etf' THEN 'index_or_name_rule'
            ELSE 'code_rule' END AS basis,
       i.classification_system,i.as_of_date AS industry_date,i.fetched_at AS industry_seen,
       i.l1_code,i.l1_name,i.l2_code,i.l2_name,i.l3_code,i.l3_name,
       coalesce(volume>0 AND asset IS NOT NULL AND (kind='stock' OR
          (profile_date=$day AND list_date <= $day)),false) AS candidate
FROM tagged t LEFT JOIN industry i ON t.kind='stock' AND t.symbol=i.symbol
ORDER BY t.symbol
