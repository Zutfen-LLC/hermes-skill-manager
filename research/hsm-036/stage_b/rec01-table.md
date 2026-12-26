|Fixture|Input tokens|Prompt chars/UTF-8 bytes|Request bytes|Pairs/movable|Cap|Completion|Reasoning|Visible*|Finish|JSON object|Expected → matched IDs (pairs/movable)|Latency s|USD|
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
|t01-cistern-desalting|879|3291/3291|3656|6/3|2000|2000|2000|0|length|False|6 → 0 of 0 rows / 3 → 0 of 0 rows|14.26|0.000674142|
|t02-glasshouse-shading|1089|4397/4397|4775|6/9|2000|2000|2000|0|length|False|6 → 0 of 0 rows / 9 → 0 of 0 rows|14.632|0.000670376|
|t03-harbor-crane-signals|508|1984/1984|2332|0/5|2000|489|213|276|stop|True|0 → 0 of 0 rows / 5 → 5 of 5 rows|3.298|0.000169204|
|t04-botanical-press|592|2305/2305|2654|1/6|2000|2000|2000|0|length|False|1 → 0 of 0 rows / 6 → 0 of 0 rows|18.586|0.000621670|
|t05-vault-door-seals|624|2281/2281|2631|3/2|2000|1647|1277|370|stop|True|3 → 3 of 3 rows / 2 → 2 of 2 rows|9.363|0.000521024|
|t06-night-ferry-ledger|423|1648/1648|1992|2/0|2000|2000|2000|0|length|False|2 → 0 of 0 rows / 0 → 0 of 0 rows|13.809|0.000605108|

Returned verdicts (pair list / movable list):

- t03-harbor-crane-signals: (none) / `b0005:relocate`, `b0006:relocate`, `b0018:relocate`, `b0019:relocate`, `b0020:relocate`
- t05-vault-door-seals: `p01:distinct`, `p02:distinct`, `p03:distinct` / `b0003:keep`, `b0005:keep`
