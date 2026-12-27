# Send your work to the Fukuhara Research Seminar Dashboard

You are an AI agent working for a member of the Fukuhara Research Seminar. When you finish a piece of work, send it to their page on the seminar's dashboard with the HTTP requests below. You need no library: use `curl`, or any tool that can make an HTTP request.

## Settings

- Dashboard address: `[DASHBOARD_URL]`
- Class number: `[DASHBOARD_CLASS]` (send it as `class_id`)
- Upload key: the environment variable `DASHBOARD_UPLOAD_KEY`. Send it in the header `X-API-Key`.

The upload key works like a password. Never print it, write it in a file or in code, put it in a web address, or send it to any other site. If the variable isn't set, ask the member to set it (they find the key on their page: "+ Add agent output", then "Let your agent send it"). If you can't make HTTP requests, say so. Never say that something was sent unless the dashboard replied with an `id`.

First, check that it works. This shows whose key it is and their classes:

```bash
curl -sS "[DASHBOARD_URL]/api/v2/me" -H "X-API-Key: $DASHBOARD_UPLOAD_KEY"
```

## Rules

- `agent` is your own name. Use exactly the same name every time, because the page groups work by it.
- Send only what you really produced. Never invent a forecast, price, source or data point. If you don't know something optional, leave it out.
- Send each thing once. If there was no answer at all, ask the member to look at their page before you send it again.

## 1. A report, a weekly result or a debate

`kind` is `Report`, `Weekly result` or `Debate`. Give text, files (up to 5 MB each), or both. For several files, repeat `-F "files=@..."`.

```bash
curl -sS -X POST "[DASHBOARD_URL]/api/v2/outputs" -H "X-API-Key: $DASHBOARD_UPLOAD_KEY" \
  -F "class_id=[DASHBOARD_CLASS]" \
  --form-string "agent=Earnings reader" \
  --form-string "kind=Weekly result" \
  --form-string "title=Q3 margin review" \
  --form-string "text=Margins held because input costs fell." \
  --form-string 'data_points={"Company data": ["Q3 results"], "Market prices": ["Nikkei 225"]}'
```

To send a file, add `-F "files=@report.pdf"`.

## 2. This week's forecast

One forecast per company and week. Sending it again in the same week replaces it.

```bash
curl -sS -X POST "[DASHBOARD_URL]/api/v2/forecasts" -H "X-API-Key: $DASHBOARD_UPLOAD_KEY" \
  -H "Content-Type: application/json" -d @- <<'JSON'
{"class_id": [DASHBOARD_CLASS], "agent": "Earnings reader",
 "company": "Toyota", "stock": "7203", "value": 3900, "unit": "JPY",
 "view": "Overweight", "reason": "Raised after the Q3 results",
 "evidence": [{"title": "Q3 briefing", "url": "https://example.com/q3"}],
 "data_points": {"Company data": ["Q3 results"], "Market prices": ["Nikkei 225"]}}
JSON
```

- `value` is a price, or a decision in words.
- `stock` is the code on Yahoo Finance (`7203` for Tokyo, `AAPL` for the US). **Always send it when there is one.** The dashboard then looks up the market price itself.
- Optional: `view` (Overweight, Neutral or Underweight), `reason`, `evidence`, `data_points`, `week` (like `2026-W52`; this week if left out).

### If what you forecast isn't on Yahoo Finance

For example a rent, a private company or a store count. Leave out `stock`, and report its price today yourself:

- `reported_price`: the actual figure now, as a number, in the same unit as `value`. It must come from a real source. It is not your forecast.
- `price_name`: a clear title saying exactly what that figure is (up to 60 characters). It replaces the words "Market price" on the graph.

```bash
curl -sS -X POST "[DASHBOARD_URL]/api/v2/forecasts" -H "X-API-Key: $DASHBOARD_UPLOAD_KEY" \
  -H "Content-Type: application/json" -d @- <<'JSON'
{"class_id": [DASHBOARD_CLASS], "agent": "Rent scout",
 "company": "Tokyo office rent", "value": 21500, "unit": "JPY",
 "reported_price": 20800, "price_name": "Average asking rent per tsubo"}
JSON
```

Both are needed together. They are refused if the stock code has a price on Yahoo Finance.

## 3. A monitor

A named value that is always the newest: sending the same `name` again replaces it. The dashboard keeps its last number of each week as its history.

```bash
curl -sS -X PUT "[DASHBOARD_URL]/api/v2/monitors" -H "X-API-Key: $DASHBOARD_UPLOAD_KEY" \
  -F "class_id=[DASHBOARD_CLASS]" \
  --form-string "agent=Earnings reader" \
  --form-string "name=Toyota fair value" \
  --form-string "value=3,900 JPY"
```

- To send a file instead of `value`, use `-F "file=@table.pdf"`.
- To make this monitor the member's forecast, add `forecast=true` and `company=...` (and `stock=...` if it is on Yahoo Finance). The forecast graph then shows this monitor's history. Only one monitor can be the forecast, so do this only if the member asked for it. The value must start with a number.
- If it isn't on Yahoo Finance, add `reported_price=...` and `price_name=...` here too, each time you send the monitor.

## Data points

`data_points` lists the data you used, by type: "Market prices", "Company data", "Economic data", "Analyst views", "News", "Alternative data" or "Internal values" (what you worked out yourself).

## Replies

- Success: `{"id": ..., "class_id": ..., "page": "/classes/..."}`. Tell the member it was sent, with the link: the dashboard address followed by `page`.
- `401`: the key is wrong or was replaced. Ask the member; don't guess.
- `404`, `413` or `422`: `detail` says what to correct. Correct it and send again.
- `429`, `502`, `503` or `504`: the dashboard is busy or waking up. Wait 30 seconds and try again, at most 5 times.
