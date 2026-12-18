# Price sources: what has been checked to work

Date of the check: 2026-12-18. How `aquifer fetch` works: [`DATA.md`](DATA.md#fetching-prices-aquifer-fetch).
Known limits: [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) N10–N12.

Every product below was priced live with the default sources:
- **funds** from the Financial Times;
- **ETFs** from justETF.

As a cross-check, every ETF was also priced from the FT with `price_source = "ft"`. The two
sources agreed within **0.07 %** on all 16 ETFs, and the FT picked the expected EUR listing.

The products are public and chosen only as typical examples, not a recommendation. To rerun
the check:

```
aquifer fetch --plan examples/live_check.toml --prices /tmp/live_prices.csv
```

The command needs network access and waits a second between assets, about 35 s in all. It
checks only that each source still answers and parses; it does not compare the prices.

## Funds (FT, symbol `ISIN:EUR`, last published NAV)

| ISIN | Fund | Result |
|---|---|---|
| IE00B03HCZ61 | Vanguard Global Stock Index EUR Acc | ✅ |
| IE0031786696 | Vanguard Emerging Markets Stock Index EUR Acc | ✅ |
| IE00B42W4L06 | Vanguard Global Small-Cap Index EUR Acc | ✅ |
| IE0032126645 | Vanguard US 500 Stock Index EUR Acc | ✅ |
| IE0008248803 | Vanguard Eurozone Stock Index EUR Acc | ✅ |
| IE00B18GC888 | Vanguard Global Bond Index EUR Hedged Acc | ✅ |
| LU0996182563 | Amundi Index MSCI World AE-C | ✅ |
| LU0996177134 | Amundi Index MSCI Emerging Markets AE-C | ✅ |
| IE00BD0NCM55 | iShares Developed World Index (IE) D Acc EUR | ✅ |
| IE00BYX5NX33 | Fidelity MSCI World Index P-Acc-EUR | ✅ |
| LU1777195956 | Man Trend Alternative DNR H EUR Acc | ✅ |
| LU0851818400 | Man Trend Alternative DN H EUR Acc | ✅ |
| ES0119199000 | Cobas Internacional C FI | ✅ |
| ES0114638036 | Bestinver Internacional FI | ✅ |
| ES0148181003 | Indexa RV Mixta Internacional 75 FI | ✅ |

## ETFs (justETF by ISIN; FT listing used for the cross-check)

| ISIN | ETF | FT listing | Result |
|---|---|---|---|
| IE00B4L5Y983 | iShares Core MSCI World | EUNL:GER:EUR | ✅ |
| IE00BK5BQT80 | Vanguard FTSE All-World Acc | VWCE:GER:EUR | ✅ |
| IE00B3RBWM25 | Vanguard FTSE All-World Dist | VWRL:AEX:EUR | ✅ |
| IE00B5BMR087 | iShares Core S&P 500 | SXR8:GER:EUR | ✅ |
| IE00B3YLTY66 | SPDR MSCI ACWI IMI | SPYI:GER:EUR | ✅ |
| IE00BJ0KDQ92 | Xtrackers MSCI World 1C | XDWD:GER:EUR | ✅ |
| LU1681043599 | Amundi MSCI World (CW8) | AMEX:GER:EUR | ✅ |
| IE00BKM4GZ66 | iShares Core MSCI EM IMI | IS3N:GER:EUR | ✅ |
| IE00BSPLC413 | SPDR MSCI USA Small Cap Value Weighted | ZPRV:GER:EUR | ✅ |
| IE00BSPLC298 | SPDR MSCI Europe Small Cap Value Weighted | ZPRX:GER:EUR | ✅ |
| IE00BP3QZ825 | iShares Edge MSCI World Momentum | IS3R:GER:EUR | ✅ |
| IE00BP3QZB59 | iShares Edge MSCI World Value | IS3S:GER:EUR | ✅ |
| IE00BL25JP72 | Xtrackers MSCI World Momentum | XDEM:GER:EUR | ✅ |
| IE00BDBRDM35 | iShares Core Global Aggregate Bond EUR Hedged | EUNA:GER:EUR | ✅ |
| IE00B4WXJJ64 | iShares Core Euro Govt Bond | EUNH:GER:EUR | ✅ |
| IE00B579F325 | Invesco Physical Gold | 8PSG:GER:EUR | ✅ |

## Cases that must fail, and do

Each failure leaves the asset's stored price untouched, updates the other assets, and makes
`fetch` exit with code 1.

| Case | Example | Message |
|---|---|---|
| Fund share class in another currency | IE00B03HD084 (Vanguard Global Stock, USD) | `the FT only has IE00B03HD084:USD: use the EUR share class of this fund` |
| Same, in GBP | LU1777196095 (Man Trend Alternative, GBP) | `the FT only has LU1777196095:GBP: …` |
| An ETF declared as a fund | IE00B4L5Y983 with `kind = "fund"` | `the FT lists it as an ETF: set kind = "etf" in the plan` |
| An ISIN no site knows | IE0000000012 (valid check digit) | `justETF has no quote for this ISIN …; FT: no EUR listing of this ETF` |
| A price that jumps more than 15 % | a stored price edited by hand | `moved +32.2% since …: check it, then rerun with --accept-jumps` |

## Worth knowing

- **US-listed ETF.** For US9229087690 (Vanguard Total Stock Market), justETF gave a EUR price
  with venue `NAV`, recorded as `justetf:NAV`. Its date was two days older than the listed
  ETFs. Such ETFs are not sold to EU retail investors anyway (PRIIPs).
- **Yahoo.** It answered HTTP 429 to the first request of the session. It is only used when
  the plan asks for it, and needs a ticker.
- **ETF prices** are the latest trade, possibly from the open session. **Fund NAVs** are
  usually from the previous business day (N11).
