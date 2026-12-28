-- One row per finding, with the raw fields retained in the daily report.
WITH prices AS (
    SELECT *, count(*) OVER (PARTITION BY symbol) AS copies
    FROM daily_bars_adj WHERE trade_date = $day
), states AS (
    SELECT symbol, status FROM trading_status WHERE trade_date = $day
), universe AS (
    SELECT coalesce(i.symbol,p.symbol) AS code, i.asset_type, i.list_date, i.delist_date,
           p.symbol IS NOT NULL AS present, p.copies, s.status, p.source,
           p.open, p.high, p.low, p.close, p.volume, p.amount, p.adj_is_exact, p.hfq_close
    FROM instruments i FULL JOIN prices p USING(symbol)
    LEFT JOIN states s ON s.symbol=coalesce(i.symbol,p.symbol)
    WHERE right(coalesce(i.symbol,p.symbol),3) IN ('.SH','.SZ')
)
SELECT code, severity, reason, asset_type, status, source, open, high, low, close, volume, amount
FROM universe, LATERAL (VALUES
 ('block','duplicate', copies>1),
 ('block','unknown_instrument', present AND asset_type IS NULL),
 ('block','missing_session', NOT present AND list_date <= $day AND
    (delist_date IS NULL OR delist_date>=$day) AND coalesce(status,'unknown') NOT IN ('suspended','delisted')),
 ('review','unknown_listing', list_date IS NULL AND delist_date IS NULL),
 ('info','suspended', status='suspended'),
 ('review','status_conflict', present AND volume>0 AND
    (status IN ('suspended','delisted') OR list_date>$day OR delist_date<$day)),
 ('info','no_trade', present AND volume=0 AND status IS DISTINCT FROM 'suspended'),
 ('block','invalid_volume', present AND (volume IS NULL OR volume<0 OR NOT isfinite(volume))),
 ('block','invalid_amount', present AND (amount<0 OR NOT isfinite(amount))),
 ('review','amount_missing', volume>0 AND (amount IS NULL OR amount=0)),
 ('review','zero_volume_amount', volume=0 AND amount>0),
 ('block','ohlc', volume>0 AND (open IS NULL OR close IS NULL OR high IS NULL OR low IS NULL
    OR NOT isfinite(open+close+high+low) OR low<=0 OR low>least(open,close)
    OR high<greatest(open,close))),
 ('block','unit_scale', volume>0 AND amount>0 AND close>0 AND amount/volume/close NOT BETWEEN 0.5 AND 2),
 ('review','vwap_outside_range', volume>0 AND amount>0 AND
    amount/volume NOT BETWEEN low*0.99 AND high*1.01),
 ('block','adjustment', volume>0 AND asset_type IN ('stock','etf','lof') AND
    (adj_is_exact IS NOT TRUE OR hfq_close IS NULL OR NOT isfinite(hfq_close) OR hfq_close<=0)),
 ('info','cdr_excluded', asset_type='cdr' AND present)
) issues(severity,reason,hit)
WHERE hit
ORDER BY code,reason
