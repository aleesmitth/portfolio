# Portfolio tracker

A local web app that puts Balanz and IEB investments together, in dollars.

## Use

1. Double-click `run.bat`. It opens http://127.0.0.1:8766. Close its window to stop it.
2. Drop in IEB's "Resumen de Cuenta" PDFs and the Balanz results export.
3. When you have newer files, import them too. Overlaps are counted once.

The eye beside the total puts dots in place of every figure, for when someone else can see the screen.
Dates, names, colours and the shape of the charts stay. It's remembered on each device.

Needs Python 3.10+. Imported copies are kept in `data/imports`. Only ticker symbols are sent
out, to Yahoo Finance and data912 for prices; exchange rates come from ArgentinaDatos. The days
companies report earnings come from the web version's page, in one list for every ticker.

## How it calculates

- **Dollars at each day's rate.** Every purchase, sale, dividend and cost uses the rate of its own day (CCL, or MEP if chosen). On some holidays the published buying and selling rates are far apart (over 10%): that day uses the one before.
- **Prices repeated from another day aren't used.** Now and then Yahoo lists the previous price again for much of the market, after a holiday or when it misses a close. When far more prices than usual stand still on one day, those come from data912 instead, or follow the US share, as on holidays in Argentina. It's worked out from the prices themselves, for any date.
- **IEB's own dollar figures are different**, because it converts at a lower rate, close to the official one. In pesos the two match.
- **Return** is time-weighted. **Yearly return** is XIRR, on the money while it was invested.
- **Sales** use the oldest purchase first (FIFO).
- **It works with IEB, Balanz or both.** With both, you can see each one or the two together. The data section shows them apart: up to which day each one goes, whether you still hold anything there, and so which one needs a newer file.
- **It always opens on "Both"**, with everything you did at the two brokers. Choosing one lasts until you close it.
- **If you moved everything from Balanz to IEB**, "IEB portfolio" has what you traded at IEB, plus the holdings moved from Balanz, from the day they were bought there and at the price paid. "Closed at Balanz" has only what was bought and sold there, and the two add up to "Both".
- **Balanz dividends** on a ticker that was partly moved are split by units held that day.
- **S&P 500 comparison** on Overview puts your new money into the index on the days you invested it and never sells, dividends reinvested. Money from a sale that you invest again isn't new: it was already in the index. The "?" also gives the result of copying your sales: selling the same dollars of the index each time you sold, and buying them back when you bought again.
- **Overview's return chart** shows the S&P 500, and the Nasdaq 100 if you ask for it: the names above the chart show and hide each line. Charts of a single ticker work the same way. Each device remembers it.
- **The % under Profit** is on the money you put in: today's value, cash included, less the profit. The "Your profit over time" chart gives the same % for any day, and can be drawn in % so that old gains are as visible as today's.
- **Returns cover invested money only**, not idle cash.
- **CAGR**, in Performance, is the return since your first purchase as a rate per year, worked out the same way for you and for the S&P 500. "Yearly return" is another measure: it also counts when you added money, and how much.
- **`Gastos` on Balanz dividends counts as a cost**, as its file says, even though on some it's about as much as the dividend itself and Balanz publishes a much lower fee.
- **The gear** at the top chooses the cards with figures at the top of each section, and their order, out
  of about 50. Each device keeps its own choice.
- **Two sections are in parts.** Holdings has what you hold now and every ticker you've ever traded. Activity has how your trading went, the money that came in and out, and the history of trades.
- **"What moved it"** is what each investment added or took on the last day. In Performance, selecting a day in the calendar shows the same for that day.
- **A ticker's own window** shows everything done in it at both brokers, even while you're looking at only one. Its chart goes back as far as Yahoo Finance does. Before your first trade a CEDEAR's line follows the US share price, converted to CEDEAR units, and prices from before a split are shown in today's units.
- **"US share"** beside each trade of a CEDEAR is where the US share was when you traded, with that day's close below. Brokers' files don't give the hour, so it's worked out from your CEDEAR price and that day's hourly quotes of both; against real 5-minute prices it was typically 0.14% off, and within 0.5% nine times in ten. Only the close is shown when that can't work: a price from the first moments of the day, before the CEDEAR caught up, or a trade paid in dollars. Both are adjusted for later splits, as charting sites do.
- **"US break-even"** is the US share price at which your CEDEARs would be worth what they cost, purchase costs included. It assumes the CEDEAR follows the share from today's prices and exchange rate, and leaves out the cost of selling. **"What if the price moves?"** makes the same assumption.
- **Days the Argentine market was closed** are valued at the US price, using the usual relation between each CEDEAR and its share over all its quoted days. Against real quotes it's typically 0.2% off.
- **Clicking a ticker's chart** shows your average cost at the end of that day, oldest units sold first.
- **"Was selling a good call?"** compares what a sale brought in with today's value of the same units. Splits after the sale are taken into account, and a sale gets no verdict if its CEDEAR and US prices disagree. It lists your sales by date, the latest first, or adds them up by ticker. Each device remembers which.
- **"Did trading pay off?"** compares what your stocks and CEDEARs made with never having sold any in the period. You'd still have what you held at its start, and what new money bought, the same idea as the S&P 500 comparison: a purchase paid for by a sale wouldn't have happened. Both sides include trading costs and leave dividends out, because those of shares already sold aren't known.
- **"Next earnings"** has the days companies have confirmed. Until then it's an estimate, shown as "around": the same week as last year. Over a year of real dates that was the same day 57% of the time, and within a week 97%.
- **Holdings and Performance have no period to choose.** Holdings is as of today, and Performance covers everything since your first purchase.
- **A ticker against the S&P 500** puts each purchase's dollars in the index on the same day and takes them out when those units were sold, dividends included. The lines on its chart are prices only; each index is drawn from the ticker's starting price, with its real value written beside it.
- **Colours mean the same in every chart:** blue is yours (your portfolio, what you deposit and withdraw), grey is what it's compared with (the indexes, the money put in, your average cost), green is gained or received and red is lost or paid. On price charts, ▲ is a purchase and ▼ a sale.
- **"What each broker charges"** compares the two, so it always covers every trade at both, even while you're looking at only one. IEB charges no commission, but its list leaves out the post-trade rights, so the cost is the cash moved less the amount traded. IEB's fixed fee for each month with trades (`NDMP`) is shown apart from its other account charges (`ND`), which the statement doesn't explain. Balanz's file has no account fees, only the costs of trades, cauciones and dividends.
- **Totals in Activity** follow the period and view selected, and count everything: shares, CEDEARs,
  bonds and funds. Win rate, average win, profit factor, time held and best trade leave out funds
  and same-day bond conversions, which only move cash or change currency.
- **Funds and unquoted bonds** are valued between the prices of your own trades. Corporate bonds
  and letras rarely have a public history, so while you hold one it also uses today's price.
- **Dividends IEB hasn't moved to your cash account yet** are part of your cash. IEB lists them as one
  more security (`DOLARUSA`), sometimes for months.
- **Movements IEB has never shown before** still count, by what they did to your cash and units, and
  the tracker warns you to check them.
- **Files can overlap**, and be imported in any order: each movement counts once. With several
  accounts at IEB, each one's movements are kept apart.

## Web version

The same tracker as a web page, for the phone or any browser. There's no server: the page runs
these same Python files inside the browser. Your files are kept in that browser, on that device,
and are never sent anywhere. Each device has its own copy, so import new files on each one.
On a phone, add the page to the home screen first and import your files there: browsers may
clear the storage of a page that hasn't been opened for a while.

The page moves to a new version by itself when it's opened or brought back to the front. The icon,
the loading screen and the Share option belong to the phone: it updates them days later, or on
installing again.

On a phone it works like an app: swipe to go through the sections and their parts, pull down to
update prices, tap the title to go to the top, and go back to close a ticker or return to Overview.
It opens with the figures from last time, kept on the device, and updates them a few seconds later.
The eye beside the total hides every number, and stays as you left it. On Android, a statement can
be added from any other app with its Share button, choosing Portfolio.

Yahoo Finance refuses web pages, so a GitHub job (`.github/workflows/web.yml`) downloads its
prices every half hour while the markets trade, and publishes them with the page. Each download
replaces the one before, on GitHub and on your device; if one fails, the last prices stay. It covers every
ticker in `assets.json`, so what's published doesn't tell what anyone owns. Once a day it does the same
with the days companies report earnings. data912 and ArgentinaDatos are asked by the page itself. GitHub pauses scheduled jobs after 60 days
without changes to the repository, and sends an email with a button to turn them back on.

To try it on this computer: `python web/build.py site`, `python web/prices.py site/prices`, then
serve the `site` folder with any web server.

## Checking it

Data compares the tracker with everything your files print, each time: units and cash after every
movement, the value and result of IEB's last statement, the costs of each trade, and that no row was
left out. If something doesn't match, Overview says so at the top.

For a deeper check, with the tracker open, double-click `audit.bat`. It recalculates everything from the
imported files with separate code and compares it with the tracker, number by number. It takes
less than a minute and needs exactly one Balanz file and at least one from IEB. PDFs are checked
as the converter read them; the converter itself compares each PDF with the totals IEB prints
in it. The audit can't prove market prices or exchange rates, which come from elsewhere.

## What isn't in this repository

Your spreadsheets, statements and saved prices stay on your computer: `data/` and every Excel
or PDF file are ignored by git. On a new computer, import your files again.

## Files

| File | Does |
|---|---|
| `importers.py` | Reads the Balanz spreadsheet and the IEB workbooks |
| `market.py` | Prices and exchange rates, cached in `data/market.json` |
| `history.py` | Long price history for a ticker's chart, saved in `data/history` for a day |
| `moments.py` | US price at the moment of each trade, saved in `data/moments` |
| `portfolio.py` | Lots, returns, risk |
| `app.py`, `static/` | Local server and pages |
| `assets.json` | Company names and sectors |
| `audit.py`, `audit.bat` | The independent check above |
| `test_tracker.py` | `python -m unittest` |
| `web/`, `.github/` | The web version: `browser.py` and `worker.js` run the tracker in the page, `prices.py` publishes prices, `build.py` puts it together, `test_web.py` checks it |
| `ieb-converter/` | Reads IEB's PDF statements. A separate app with its own README and page; the tracker runs its `convert.py` for each PDF, so a change there works in both |
