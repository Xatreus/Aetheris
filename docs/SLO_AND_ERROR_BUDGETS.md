# Availability and burn rates

`POST /v1/slo/evaluate` is a standalone simulation over one caller-supplied aggregate. It requires positive traffic and a target strictly between zero and one. Example

```json
{
  "service": "support",
  "window_hours": 24,
  "total_requests": 10000,
  "failed_requests": 1,
  "target_availability": 0.9999
}
```

Allowed failures equal total requests times one minus the target availability. The comparison uses decimal arithmetic before display rounding. Failures strictly above the allowance breach the budget. Using at least 80% of it without exceeding it is at risk. At exactly one failure in the example the full budget is consumed and the outcome is `at_risk`.

Observed error rate divided by allowed error rate gives burn rate. A second warning at 2× over the same window would be unreachable because it already implies a breach.

`POST /v2/decisions/{id}/canary` measures actual request counters over five minutes. It also reports an hourly rate where every request series has at least 660 samples at the expected five-second cadence. Sustained burn of at least 14.4× in both windows flags review. This initial threshold needs calibration for each service. A shorter history leaves the hourly field absent. Do not treat its absence as a long-window pass.

The canary is a point-in-time review. Schedule repeated measurement through your deployment system if needed. A five-minute estimate has no authority over the full SLO accounting period. See [Google SRE guidance](https://sre.google/workbook/alerting-on-slos/) for multiwindow alerts and low-traffic tradeoffs.
