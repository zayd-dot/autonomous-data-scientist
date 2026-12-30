# Benchmark — multi-agent vs single-agent

Model `qwen2.5-14b-ads` via `ollama` · 8 tasks · 20261228-194901

SQL success = share of SQL attempts that returned a result. Format failures = LLM replies that did not match the required schema.

| System | Accuracy | Easy | Medium | Hard | SQL success | Format failures | Median latency | Mean tokens | Mean cost | Cost / correct |
|---|---|---|---|---|---|---|---|---|---|---|
| multi_agent | **75%** | 1.0 | 0.5 | – | 59% | 6 | 860.17s | 44,793 | \$0.0000 | \$0.0000 |
| single_agent | **38%** | 0.25 | 0.5 | – | 67% | 18 | 113.19s | 34,551 | \$0.0000 | \$0.0000 |

## Per task

| Task | Difficulty | System | Correct | Gold | Predicted | Latency | Tokens | SQL errors |
|---|---|---|---|---|---|---|---|---|
| q01_total_q3 | easy | multi_agent | ✅ | 1.371e+07 | 1.371e+07 | 118.46s | 7,433 | 0/1 |
| q01_total_q3 | easy | single_agent | ✅ | 1.371e+07 | 1.371e+07 | 100.03s | 11,162 | 0/2 |
| q02_hoh_pct | easy | multi_agent | ✅ | -5.725 | -5.7 | 270.39s | 14,691 | 0/2 |
| q02_hoh_pct | easy | single_agent | ❌ | -5.725 | result | 62.07s | 2,288 | 0/2 |
| q03_region_decline | medium | multi_agent | ✅ | EMEA | EMEA | 842.49s | 50,198 | 1/7 |
| q03_region_decline | medium | single_agent | ❌ | EMEA | Region with largest revenue decrease | 51.56s | 2,120 | 2/2 |
| q04_emea_segment | medium | multi_agent | ❌ | Enterprise | Consumer | 1151.89s | 72,006 | 7/12 |
| q04_emea_segment | medium | single_agent | ✅ | Enterprise | Enterprise | 149.7s | 6,126 | 0/1 |
| q05_category_units | medium | multi_agent | ✅ | Electronics | Electronics | 1366.94s | 90,145 | 2/7 |
| q05_category_units | medium | single_agent | ✅ | Electronics | Electronics | 231.22s | 15,175 | 3/5 |
| q06_electronics_price | medium | multi_agent | ❌ | 17.19 | None | 1150.06s | 66,147 | 3/7 |
| q06_electronics_price | medium | single_agent | ❌ | 17.19 | None | 91.38s | 0 | 0/0 |
| q07_channel_orders | easy | multi_agent | ✅ | Partner | Partner | 877.85s | 46,462 | 7/10 |
| q07_channel_orders | easy | single_agent | ❌ | Partner | Retail | 126.36s | 4,862 | 0/3 |
| q08_dec_customers | easy | multi_agent | ✅ | 1,062 | 1,062 | 173.56s | 11,267 | 0/3 |
| q08_dec_customers | easy | single_agent | ❌ | 1,062 | None | 4499.51s | 234,681 | 0/0 |

![accuracy](accuracy.png)

![tokens](tokens.png)
