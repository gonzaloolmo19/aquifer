r"""Download and align the monthly returns used by ``research/shield_study.py``.

Sources (public academic data; not redistributed here, the output is git-ignored):

* Kenneth R. French Data Library, developed markets:
  - market = ``Mkt-RF + RF`` from *Developed 3 Factors*;
  - small cap value = ``SMALL HiBM`` (value-weighted) from *Developed 6 Portfolios ME/BE-ME*;
  - momentum = ``BIG HiPRIOR`` (value-weighted) from *Developed 6 Portfolios ME/Prior 12-2*;
  - risk-free rate = ``RF`` (US one-month T-bill).
* AQR, *Time Series Momentum: Factors, Monthly*: the ``TSMOM`` excess return of
  Moskowitz, Ooi & Pedersen (2012), a 12-month trend strategy across asset classes.

All returns are in USD, as decimals. Writes ``research/data/shield_returns.csv`` with columns
``month,rf,world,scv,mom,tsmom``, over the months that every series covers::

    python research/fetch_shield_data.py
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Final

FRENCH: Final = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
AQR_TSMOM: Final = (
    "https://www.aqr.com/-/media/AQR/Documents/Insights/Data-Sets/"
    "Time-Series-Momentum-Factors-Monthly.xlsx"
)
OUT: Final = Path(__file__).resolve().parent / "data" / "shield_returns.csv"
_NS: Final = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "aquifer-research"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data: bytes = response.read()
    return data


def _french_monthly(name: str, column: str) -> dict[str, float]:
    """One column of the first monthly table of a French CSV file, in decimals."""
    archive = zipfile.ZipFile(io.BytesIO(_get(f"{FRENCH}{name}_CSV.zip")))
    text = archive.read(archive.namelist()[0]).decode("latin-1")
    out: dict[str, float] = {}
    header: list[str] | None = None
    for row in csv.reader(io.StringIO(text)):
        cells = [c.strip() for c in row]
        if header is None:
            if len(cells) > 1 and cells[0] == "" and column in cells:
                header = cells
            continue
        if not cells or not cells[0].isdigit() or len(cells[0]) != 6:
            if out:
                break  # end of the monthly table
            continue
        value = float(cells[header.index(column)])
        if value <= -99.99:
            raise ValueError(f"missing value in {name} {column} {cells[0]}")
        out[cells[0]] = value / 100.0
    return out


def _aqr_tsmom() -> dict[str, float]:
    archive = zipfile.ZipFile(io.BytesIO(_get(AQR_TSMOM)))
    shared = [
        "".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t"))
        for si in ET.fromstring(archive.read("xl/sharedStrings.xml")).findall("m:si", _NS)
    ]
    sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    out: dict[str, float] = {}
    column: int | None = None
    for row in sheet.findall(".//m:row", _NS):
        cells: list[str | None] = []
        for cell in row.findall("m:c", _NS):
            v = cell.find("m:v", _NS)
            if v is None or v.text is None:
                cells.append(None)
            else:
                cells.append(shared[int(v.text)] if cell.get("t") == "s" else v.text)
        if column is None:
            if "TSMOM" in cells:
                column = cells.index("TSMOM")
            continue
        if len(cells) > column and cells[0] and cells[0].isdigit() and cells[column]:
            day = dt.date(1899, 12, 30) + dt.timedelta(days=int(cells[0]))
            out[f"{day.year:04d}{day.month:02d}"] = float(cells[column] or 0.0)
    return out


def main() -> None:
    market = _french_monthly("Developed_3_Factors", "Mkt-RF")
    rf = _french_monthly("Developed_3_Factors", "RF")
    scv = _french_monthly("Developed_6_Portfolios_ME_BE-ME", "SMALL HiBM")
    mom = _french_monthly("Developed_6_Portfolios_ME_Prior_12_2", "BIG HiPRIOR")
    tsmom = _aqr_tsmom()
    months = sorted(set(market) & set(rf) & set(scv) & set(mom) & set(tsmom))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["month", "rf", "world", "scv", "mom", "tsmom"])
        for m in months:
            writer.writerow(
                [m, rf[m], market[m] + rf[m], scv[m], mom[m], tsmom[m]]
            )
    print(f"{OUT}: {len(months)} months, {months[0]} to {months[-1]}")


if __name__ == "__main__":
    main()
