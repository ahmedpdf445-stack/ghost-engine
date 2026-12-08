# Engine 3 - manipulation and spoofing detection on the order book

Generated 2026-12-08T12:31:28.869302+00:00 from the recordings in `data/live`: Binance and Bybit spot depth and trade tape from public endpoints, no account, no keys.

## What is measured

A **large quote** is a price level inside 20 bps of the touch whose notional is in the top 0.5% of level notionals in that band on that tape, and at least 10x the median level size there. The exact threshold per stream is in the table, derived from the tape rather than chosen.

A **fleeting large quote** is one that disappears within 1.5 s having traded at most 10% of itself. That is the mechanical shape of a spoof: the quote exists to move the book, not to trade.

A **layering episode** is three or more of those on the same side, placed within 500 ms of each other and pulled within 500 ms of each other.

An **imbalance reversal** is the book within 5 bps of the touch going from at least 70% one-sided to at least 70% the other way within 2 s. A **sweep and reverse** is aggressive trades in one run clearing at least 4 bps for more than the 99th percentile run notional on that tape, with the price giving back 60% or more within 5 s.

## Results

| venue | pair | depth events | trades | median level size in band | large quote threshold | levels created | large quotes | fleeting untraded | layering | imbalance reversals | sweep and reverse |
|---|---|---|---|---|---|---|---|---|---|---|---|
| binance | BTCUSDT | 4963 | 25139 | 0.00436 | 100,000 USD | 150774 | 709 | 610 | 15 | 1 | 2 |
| binance | ETHUSDT | 4978 | 10668 | 11.4334 | 214,240 USD | 48258 | 24 | 4 | 0 | 0 | 4 |
| binance | SOLUSDT | 4823 | 3642 | 2769.552 | 261,642 USD | 764 | 0 | 0 | 0 | 2 | 0 |
| bybit | BTCUSDT | 21656 | 14253 | 0.008255 | 52,550 USD | 96001 | 590 | 535 | 61 | 4 | 1 |
| bybit | ETHUSDT | 24092 | 6714 | 1.23743 | 50,000 USD | 115989 | 219 | 212 | 33 | 2 | 2 |
| bybit | SOLUSDT | 13301 | 3113 | 319.59655 | 232,440 USD | 1477 | 1 | 0 | 0 | 1 | 0 |

Base rate, so a reader can judge how ordinary the pattern is before believing a flag:

| venue | pair | share of large quotes fleeting and untraded | median life of large quotes | notional in fleeting quotes |
|---|---|---|---|---|
| binance | BTCUSDT | 0.86 | 300.0 ms | 92,138,433 USD |
| binance | ETHUSDT | 0.167 | 10900.0 ms | 939,231 USD |
| binance | SOLUSDT | None | None ms | 0 USD |
| bybit | BTCUSDT | 0.907 | 100.0 ms | 35,626,562 USD |
| bybit | ETHUSDT | 0.968 | 21.0 ms | 16,278,102 USD |
| bybit | SOLUSDT | 0.0 | 67200.0 ms | 0 USD |

### binance BTCUSDT: largest fleeting quotes

| side | price | size | notional USD | placed | pulled | life ms | distance from mid bps | traded | book moved bps |
|---|---|---|---|---|---|---|---|---|---|
| bid | 45042.36 | 8.61494 | 388,037 | 11:03:16.914 | 11:03:17.714 | 800.0 | 12.5 | 0.0 | -3.556 |
| bid | 44992.66 | 8.47749 | 381,425 | 11:02:42.243 | 11:02:42.414 | 171.0 | 19.75 | 0.0 | 1.337 |
| bid | 45107.82 | 6.73677 | 303,881 | 11:04:23.864 | 11:04:24.045 | 181.0 | 19.15 | 0.0 | -11.969 |
| bid | 45182.2 | 6.72449 | 303,827 | 11:04:24.045 | 11:04:24.414 | 369.0 | 17.57 | 0.0 | 3.817 |
| bid | 45053.15 | 6.70623 | 302,137 | 11:03:16.914 | 11:03:17.714 | 800.0 | 10.11 | 0.0 | -3.556 |
| bid | 45054.13 | 6.61635 | 298,094 | 11:03:05.014 | 11:03:06.514 | 1500.0 | 15.98 | 0.0 | 5.375 |
| bid | 45216.21 | 5.17201 | 233,859 | 11:06:29.414 | 11:06:29.514 | 100.0 | 18.31 | 0.0 | 0.0 |
| bid | 45205.99 | 5.17265 | 233,835 | 11:06:28.414 | 11:06:28.514 | 100.0 | 19.49 | 0.0 | 2.996 |
| bid | 45210.37 | 5.17168 | 233,814 | 11:06:31.614 | 11:06:31.714 | 100.0 | 17.85 | 0.0 | -1.353 |
| bid | 45203.07 | 5.1725 | 233,813 | 11:06:33.714 | 11:06:33.814 | 100.0 | 19.45 | 0.0 | 0.0 |
| bid | 45208.91 | 5.17168 | 233,806 | 11:06:31.114 | 11:06:31.214 | 100.0 | 18.17 | 0.0 | 0.0 |
| bid | 45205.99 | 5.17168 | 233,791 | 11:06:32.114 | 11:06:32.214 | 100.0 | 17.86 | 0.0 | 0.0 |

### binance BTCUSDT: layering episodes

| side | quotes | first placed | last pulled | span ms | total notional USD | prices | lifetimes ms |
|---|---|---|---|---|---|---|---|
| bid | 4 | 11:02:42.114 | 11:02:42.614 | 500.0 | 792,072 | [44992.66, 45051.23, 45152.75, 45152.76] | [129.0, 171.0, 100.0, 100.0] |
| bid | 3 | 11:02:42.414 | 11:02:43.014 | 600.0 | 409,908 | [45051.74, 45168.51, 45170.16] | [400.0, 300.0, 300.0] |
| bid | 5 | 11:02:43.014 | 11:02:43.614 | 600.0 | 745,650 | [45114.01, 45168.52, 45168.53, 45168.54, 45184.32] | [300.0, 100.0, 100.0, 200.0, 100.0] |
| bid | 3 | 11:02:43.714 | 11:02:44.414 | 700.0 | 432,813 | [45111.09, 45183.03, 45183.33] | [200.0, 100.0, 200.0] |
| bid | 4 | 11:03:16.514 | 11:03:17.714 | 1200.0 | 907,780 | [45042.36, 45049.77, 45053.15, 45107.79] | [700.0, 800.0, 800.0, 300.0] |
| bid | 3 | 11:04:23.864 | 11:04:24.414 | 550.0 | 710,723 | [45107.82, 45182.2, 45218.45] | [181.0, 181.0, 369.0] |
| ask | 4 | 11:04:23.959 | 11:04:24.514 | 555.0 | 474,493 | [45282.01, 45282.58, 45288.8, 45299.94] | [86.0, 74.0, 95.0, 395.0] |
| ask | 3 | 11:04:24.214 | 11:04:25.014 | 800.0 | 374,693 | [45260.28, 45264.26, 45279.45] | [400.0, 100.0, 500.0] |
| bid | 3 | 11:04:25.214 | 11:04:25.714 | 500.0 | 369,330 | [45134.45, 45196.0, 45196.02] | [100.0, 400.0, 100.0] |
| bid | 3 | 11:05:16.414 | 11:05:16.714 | 300.0 | 415,874 | [45291.47, 45293.73, 45297.49] | [300.0, 200.0, 100.0] |
| bid | 5 | 11:05:17.414 | 11:05:18.114 | 700.0 | 609,601 | [45296.37, 45297.5, 45301.99, 45302.78, 45304.86] | [400.0, 300.0, 300.0, 200.0, 200.0] |
| ask | 3 | 11:05:18.214 | 11:05:18.814 | 600.0 | 349,170 | [45305.98, 45321.62, 45337.28] | [600.0, 400.0, 400.0] |

### binance BTCUSDT: sweeps that reversed

| side | prints | notional USD | from | to | move bps | retrace bps | retrace share |
|---|---|---|---|---|---|---|---|
| buy | 85 | 362,612 | 11:04:37.710 | 11:04:37.710 | 5.62 | 5.87 | 1.044 |
| buy | 69 | 120,537 | 11:05:40.841 | 11:05:40.841 | 5.92 | 3.56 | 0.601 |

### binance BTCUSDT: imbalance reversals

| from | to | start | end | window ms |
|---|---|---|---|---|
| -0.821 | 0.861 | 11:06:56.014 | 11:06:58.014 | 2000.0 |

### binance ETHUSDT: largest fleeting quotes

| side | price | size | notional USD | placed | pulled | life ms | distance from mid bps | traded | book moved bps |
|---|---|---|---|---|---|---|---|---|---|
| bid | 1414.15 | 176.8667 | 250,116 | 11:09:42.815 | 11:09:43.315 | 500.0 | 12.39 | 0.0 | 0.0 |
| bid | 1414.51 | 172.4675 | 243,957 | 11:09:17.215 | 11:09:18.315 | 1100.0 | 14.58 | 0.0 | -4.306 |
| ask | 1418.17 | 159.4633 | 226,146 | 11:09:17.015 | 11:09:17.215 | 200.0 | 8.93 | 0.0 | 0.0 |
| bid | 1414.17 | 154.8697 | 219,012 | 11:09:46.815 | 11:09:48.115 | 1300.0 | 12.11 | 0.0 | -0.283 |

### binance ETHUSDT: sweeps that reversed

| side | prints | notional USD | from | to | move bps | retrace bps | retrace share |
|---|---|---|---|---|---|---|---|
| buy | 73 | 281,423 | 11:02:55.904 | 11:02:55.919 | 4.44 | 15.35 | 3.459 |
| sell | 36 | 97,194 | 11:03:47.443 | 11:03:47.443 | 4.31 | 3.32 | 0.77 |
| buy | 47 | 110,537 | 11:04:23.798 | 11:04:23.800 | 4.09 | 9.45 | 2.309 |
| buy | 88 | 268,278 | 11:04:23.850 | 11:04:23.953 | 9.95 | 19.52 | 1.963 |

### binance SOLUSDT: imbalance reversals

| from | to | start | end | window ms |
|---|---|---|---|---|
| -0.74 | 0.708 | 11:04:23.944 | 11:04:24.295 | 351.0 |
| -0.776 | 0.72 | 11:08:25.395 | 11:08:25.495 | 100.0 |

### bybit BTCUSDT: largest fleeting quotes

| side | price | size | notional USD | placed | pulled | life ms | distance from mid bps | traded | book moved bps |
|---|---|---|---|---|---|---|---|---|---|
| bid | 45250.9 | 9.667669 | 437,471 | 11:05:33.820 | 11:05:34.180 | 360.0 | 9.68 | 0.0 | 0.0 |
| bid | 45214.9 | 9.51123 | 430,049 | 11:05:46.020 | 11:05:46.060 | 40.0 | 6.77 | 0.0 | 0.0 |
| bid | 45214.9 | 9.51123 | 430,049 | 11:05:46.840 | 11:05:47.420 | 580.0 | 6.77 | 0.0 | -0.884 |
| bid | 45214.9 | 9.51123 | 430,049 | 11:05:47.760 | 11:05:47.800 | 40.0 | 6.75 | 0.0 | 0.0 |
| bid | 45248.4 | 9.298951 | 420,763 | 11:05:34.620 | 11:05:35.400 | 780.0 | 8.52 | 0.0 | -1.656 |
| bid | 45248.4 | 9.296741 | 420,663 | 11:05:33.820 | 11:05:33.900 | 80.0 | 10.23 | 0.0 | 0.0 |
| bid | 45248.4 | 9.296741 | 420,663 | 11:05:38.940 | 11:05:38.980 | 40.0 | 10.52 | 0.0 | 0.0 |
| bid | 45248.4 | 9.296741 | 420,663 | 11:05:39.040 | 11:05:40.340 | 1300.0 | 8.98 | 0.0 | 4.836 |
| bid | 45250.9 | 9.296227 | 420,663 | 11:05:34.260 | 11:05:34.480 | 220.0 | 8.4 | 0.0 | 0.0 |
| bid | 45250.9 | 9.296227 | 420,663 | 11:05:34.600 | 11:05:35.400 | 800.0 | 8.4 | 0.0 | -1.656 |
| bid | 45250.9 | 9.296227 | 420,663 | 11:05:36.340 | 11:05:36.400 | 60.0 | 8.4 | 0.0 | 0.0 |
| bid | 45303.2 | 3.379512 | 153,103 | 11:05:56.920 | 11:05:57.820 | 900.0 | 1.43 | 0.0 | 1.379 |

### bybit BTCUSDT: layering episodes

| side | quotes | first placed | last pulled | span ms | total notional USD | prices | lifetimes ms |
|---|---|---|---|---|---|---|---|
| ask | 3 | 11:01:53.760 | 11:01:54.100 | 340.0 | 157,649 | [45076.4, 45076.4, 45076.4] | [20.0, 241.0, 20.0] |
| ask | 3 | 11:01:55.360 | 11:01:55.820 | 460.0 | 157,649 | [45076.8, 45076.8, 45076.8] | [320.0, 20.0, 19.0] |
| ask | 3 | 11:03:01.160 | 11:03:01.400 | 240.0 | 160,849 | [45259.6, 45259.6, 45267.3] | [41.0, 60.0, 20.0] |
| ask | 3 | 11:03:02.320 | 11:03:03.040 | 720.0 | 157,751 | [45248.3, 45251.0, 45255.5] | [720.0, 80.0, 60.0] |
| ask | 3 | 11:03:07.120 | 11:03:07.660 | 540.0 | 157,649 | [45180.8, 45180.9, 45186.3] | [260.0, 20.0, 40.0] |
| ask | 3 | 11:03:14.780 | 11:03:15.040 | 260.0 | 161,050 | [45172.7, 45172.7, 45172.8] | [121.0, 61.0, 79.0] |
| ask | 5 | 11:04:44.380 | 11:04:44.901 | 521.0 | 287,618 | [45230.5, 45239.1, 45242.8, 45256.1, 45259.3] | [21.0, 19.0, 20.0, 140.0, 381.0] |
| ask | 3 | 11:05:29.120 | 11:05:29.800 | 680.0 | 157,653 | [45332.6, 45335.6, 45345.0] | [280.0, 40.0, 260.0] |
| ask | 3 | 11:05:30.400 | 11:05:30.940 | 540.0 | 181,121 | [45335.1, 45341.8, 45341.9] | [260.0, 20.0, 200.0] |
| ask | 4 | 11:05:31.080 | 11:05:31.620 | 540.0 | 210,199 | [45339.2, 45341.7, 45341.7, 45341.7] | [140.0, 60.0, 40.0, 40.0] |
| bid | 4 | 11:05:33.820 | 11:05:34.180 | 360.0 | 1,109,274 | [45248.4, 45248.5, 45248.5, 45250.9] | [80.0, 80.0, 360.0, 60.0] |
| ask | 3 | 11:05:33.900 | 11:05:34.460 | 560.0 | 157,649 | [45331.9, 45331.9, 45331.9] | [240.0, 140.0, 60.0] |

### bybit BTCUSDT: sweeps that reversed

| side | prints | notional USD | from | to | move bps | retrace bps | retrace share |
|---|---|---|---|---|---|---|---|
| buy | 73 | 61,473 | 11:04:23.790 | 11:04:23.811 | 9.96 | 20.53 | 2.061 |

### bybit BTCUSDT: imbalance reversals

| from | to | start | end | window ms |
|---|---|---|---|---|
| -0.703 | 0.837 | 11:02:41.200 | 11:02:42.180 | 980.0 |
| 0.764 | -0.824 | 11:04:23.820 | 11:04:24.040 | 220.0 |
| 0.734 | -0.713 | 11:04:59.560 | 11:05:00.540 | 980.0 |
| -0.735 | 0.701 | 11:08:51.240 | 11:08:52.180 | 940.0 |

### bybit ETHUSDT: largest fleeting quotes

| side | price | size | notional USD | placed | pulled | life ms | distance from mid bps | traded | book moved bps |
|---|---|---|---|---|---|---|---|---|---|
| ask | 1417.68 | 127.88342 | 181,298 | 11:02:41.097 | 11:02:41.297 | 200.0 | 14.94 | 0.0 | 0.0 |
| bid | 1415.78 | 70.63245 | 100,000 | 11:02:47.537 | 11:02:47.558 | 21.0 | 12.73 | 0.0 | 0.0 |
| bid | 1415.5 | 70.64642 | 100,000 | 11:02:47.217 | 11:02:47.237 | 20.0 | 16.26 | 0.0 | 0.0 |
| bid | 1415.26 | 70.6584 | 100,000 | 11:03:33.157 | 11:03:33.178 | 21.0 | 13.44 | 0.0 | 0.917 |
| bid | 1415.26 | 70.6584 | 100,000 | 11:03:33.218 | 11:03:33.237 | 19.0 | 14.36 | 0.0 | 0.0 |
| bid | 1415.26 | 70.6584 | 100,000 | 11:03:33.297 | 11:03:33.318 | 21.0 | 13.44 | 0.0 | 0.0 |
| ask | 1418.13 | 70.5154 | 100,000 | 11:00:52.937 | 11:00:52.998 | 61.0 | 14.16 | 0.0 | 0.0 |
| ask | 1417.5 | 70.54674 | 100,000 | 11:02:12.759 | 11:02:12.777 | 18.0 | 13.1 | 0.0 | 0.0 |
| bid | 1413.89 | 70.72686 | 100,000 | 11:00:49.898 | 11:00:49.917 | 19.0 | 10.84 | 0.0 | 0.0 |
| bid | 1413.89 | 70.72686 | 100,000 | 11:00:50.017 | 11:00:50.158 | 141.0 | 10.84 | 0.0 | -0.777 |
| ask | 1419.79 | 62.87766 | 89,273 | 11:04:25.577 | 11:04:25.877 | 300.0 | 17.39 | 0.0 | 0.176 |
| bid | 1414.48 | 61.23676 | 86,618 | 11:09:36.937 | 11:09:36.977 | 40.0 | 13.73 | 0.0 | 0.0 |

### bybit ETHUSDT: layering episodes

| side | quotes | first placed | last pulled | span ms | total notional USD | prices | lifetimes ms |
|---|---|---|---|---|---|---|---|
| ask | 3 | 11:02:22.297 | 11:02:22.558 | 261.0 | 233,288 | [1417.68, 1417.68, 1417.82] | [20.0, 140.0, 41.0] |
| ask | 3 | 11:02:43.777 | 11:02:44.158 | 381.0 | 244,587 | [1419.38, 1419.38, 1419.38] | [21.0, 20.0, 21.0] |
| bid | 5 | 11:02:45.537 | 11:02:45.757 | 220.0 | 321,511 | [1414.91, 1414.91, 1414.91, 1414.91, 1414.91] | [22.0, 60.0, 19.0, 19.0, 20.0] |
| ask | 5 | 11:02:49.758 | 11:02:49.937 | 179.0 | 350,949 | [1419.86, 1419.86, 1420.0, 1420.0, 1420.14] | [120.0, 20.0, 20.0, 20.0, 40.0] |
| ask | 4 | 11:02:53.597 | 11:02:54.097 | 500.0 | 210,465 | [1420.0, 1420.0, 1420.0, 1420.0] | [220.0, 41.0, 79.0, 20.0] |
| ask | 5 | 11:03:18.017 | 11:03:18.217 | 200.0 | 420,354 | [1420.93, 1420.93, 1420.93, 1420.93, 1420.93] | [20.0, 19.0, 20.0, 40.0, 20.0] |
| ask | 3 | 11:03:19.217 | 11:03:19.378 | 161.0 | 163,663 | [1420.25, 1420.25, 1420.25] | [20.0, 20.0, 20.0] |
| ask | 3 | 11:03:20.537 | 11:03:21.258 | 721.0 | 190,159 | [1420.25, 1420.4, 1420.64] | [260.0, 60.0, 361.0] |
| ask | 3 | 11:03:21.277 | 11:03:21.559 | 282.0 | 190,159 | [1420.4, 1420.4, 1420.64] | [100.0, 19.0, 161.0] |
| ask | 8 | 11:03:23.159 | 11:03:23.537 | 378.0 | 515,922 | [1420.57, 1420.57, 1420.57, 1420.57, 1420.57, 1420.64, 1420.64, 1420.64] | [19.0, 19.0, 19.0, 20.0, 100.0, 19.0, 20.0, 20.0] |
| ask | 6 | 11:03:23.758 | 11:03:24.277 | 519.0 | 433,310 | [1420.33, 1420.33, 1420.64, 1420.64, 1420.64, 1420.64] | [19.0, 19.0, 180.0, 141.0, 18.0, 118.0] |
| ask | 5 | 11:03:30.777 | 11:03:31.217 | 440.0 | 354,113 | [1419.89, 1419.89, 1420.31, 1420.31, 1420.54] | [41.0, 201.0, 21.0, 19.0, 40.0] |

### bybit ETHUSDT: sweeps that reversed

| side | prints | notional USD | from | to | move bps | retrace bps | retrace share |
|---|---|---|---|---|---|---|---|
| buy | 125 | 53,570 | 11:02:55.908 | 11:02:55.915 | 4.58 | 13.56 | 2.962 |
| buy | 16 | 61,445 | 11:04:23.894 | 11:04:23.917 | 5.64 | 19.66 | 3.485 |

### bybit ETHUSDT: imbalance reversals

| from | to | start | end | window ms |
|---|---|---|---|---|
| -0.72 | 0.749 | 11:02:40.937 | 11:02:42.359 | 1422.0 |
| -0.806 | 0.704 | 11:02:55.657 | 11:02:56.297 | 640.0 |

### bybit SOLUSDT: imbalance reversals

| from | to | start | end | window ms |
|---|---|---|---|---|
| -0.941 | 0.772 | 11:04:23.876 | 11:04:24.495 | 619.0 |

## Did the book move where the quote pointed

For every fleeting large quote, the mid price change between the quote's appearance and its disappearance, signed in the direction the quote would push the book (a large bid pushing down, a large ask pushing up). A spoof that works leaves the book moved; ordinary market-making churn does not.

| venue | pair | samples | median move bps | share moved toward the quote | share moved 1 bps or more | p90 move bps |
|---|---|---|---|---|---|---|
| binance | BTCUSDT | 610 | 0.0 | 0.341 | 0.134 | 1.324 |
| binance | ETHUSDT | 4 | -0.141 | 0.0 | 0.0 | 0.0 |
| binance | SOLUSDT | 0 | - | - | - | - |
| bybit | BTCUSDT | 535 | 0.0 | 0.189 | 0.11 | 1.029 |
| bybit | ETHUSDT | 212 | 0.0 | 0.085 | 0.019 | 0.0 |
| bybit | SOLUSDT | 0 | - | - | - | - |

## Limits, stated plainly

- Public depth carries no order ids and no participant ids. A flag here is a quote pattern, not a named firm and not proof of intent. Market makers cancel constantly; the base-rate table is the honest context for every flag above.
- Resolution is bounded by the feed: Binance pushes depth every 100 ms and Bybit pushes 50 levels on change, so a quote that lived less than one push may never be observed. Counts are lower bounds.
- Bybit records 50 levels per side and Binance 1000, so behaviour deeper in the book is invisible.
- This measures the order book, not the trader behind it. Attribution needs venue identity data.

## How this is tested

The detector is validated against the real Dec 6 capture used above. Every count, base rate and follow-the-quote figure in this report comes from that tape, and the tape is in the repo's capture format so a reader can re-run it. No synthetic spoof fixture is shipped yet: the unit tests cover the empty case and the report shape, not a detected spoof. A tape built to fire the detector is the next test to write, and until it exists this paragraph is the honest statement of what is proven.
