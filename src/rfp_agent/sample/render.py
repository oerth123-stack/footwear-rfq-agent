"""Render answer keys as the messy replies a factory would really send.

Every value printed comes from the key (inputs as quoted, amounts = key's `printed` cents).
Noise changes layout, wording and number format — never a value or a fact.
Output is byte-deterministic: fixed timestamps in xlsx zips, no dates in PDFs.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from decimal import Decimal

import openpyxl
from openpyxl.styles import Alignment, Font

from rfp_agent import lines

FIXED = datetime(2027, 1, 22, 9, 0, 0)

# Clean / noisy format per factory.
FORMATS = {
    "VN": {"clean": "xlsx", "noisy": "txt"},
    "INA": {"clean": "txt", "noisy": "pdf"},
    "INB": {"clean": "xlsx", "noisy": "pdf"},
    "PT": {"clean": "pdf", "noisy": "txt"},
    "CN": {"clean": "xlsx", "noisy": "txt"},
    "KH": {"clean": "pdf", "noisy": "xlsx"},
    "MX": {"clean": "txt", "noisy": "pdf"},
}
NUMBER_STYLE = {
    "VN": "us",
    "INA": "in",
    "INB": "in",
    "PT": "eu",
    "CN": "us",
    "KH": "us",
    "MX": "us",
}
NAMES = {
    "VN": ("Lotus River Footwear Co. (fictional)", "sales@lotusriver.example"),
    "INA": ("Saffron Welt Exports Pvt. Ltd. (fictional)", "exports@saffronwelt.example"),
    "INB": ("Indigo Last Works (fictional)", "marketing@indigolast.example"),
    "PT": ("Atlântico Calçado Fino, Lda. (fictional)", "comercial@atlantico-calcado.example"),
    "CN": ("Pearl Delta Shoe Manufacturing Ltd. (fictional)", "quote@pearldelta.example"),
    "KH": ("Angkor Stitch Footwear Co., Ltd. (fictional)", "sales@angkorstitch.example"),
    "MX": ("Bajío Calzado Artesanal, S.A. de C.V. (fictional)", "ventas@bajiocalzado.example"),
}

# Factories' own line names. Missing entries fall back to the C-1 label.
OWN_NAMES = {
    "VN": {
        "Upper material 1": "Upper - main",
        "Upper material 2": "Upper - overlay",
        "Sock lining / footbed": "Insock",
        "Reinforcement / backers": "Backer/reinforce",
        "Hardware (eyelets / buckles / zips)": "Eyelets/zip",
        "Adornments / trims": "Logo/trim",
        "Midsole / wedge": "Midsole",
        "Adhesives / primers": "Cement & primer",
        "Labels / hangtags / tickets": "Labels+hangtag",
        "Master carton (amortized / pair)": "Export carton (per pr)",
        "Stitching / closing": "Stitching",
        "Lasting / assembly": "Lasting",
        "Finishing / packing": "Finishing",
    },
    "INA": {
        "Upper material 1": "Upper leather",
        "Upper material 2": "Upper leather (2)",
        "Sock lining / footbed": "Socks",
        "Reinforcement / backers": "Doubler",
        "Box toe": "Toe puff",
        "Counter": "Stiffener",
        "Adhesives / primers": "Solution & primer",
        "Hardware (eyelets / buckles / zips)": "Eyelets / fittings",
        "Labels / hangtags / tickets": "Labels & tags",
        "Master carton (amortized / pair)": "Outer carton",
        "Stitching / closing": "Closing",
        "Lasting / assembly": "Making",
    },
    "INB": {
        "Upper material 1": "Main material",
        "Lining": "Lining material",
        "Sock lining / footbed": "Sock",
        "Box toe": "Toe puff",
        "Counter": "Heel counter",
        "Midsole / wedge": "Mid sole",
        "Adhesives / primers": "Adhesive",
        "Master carton (amortized / pair)": "Carton",
        "Stitching / closing": "Upper stitching",
        "Lasting / assembly": "Lasting & sole pasting",
    },
    "PT": {
        "Upper material 1": "Pele principal",
        "Upper material 2": "Pele secundária",
        "Lining": "Forro",
        "Sock lining / footbed": "Palmilha de acabamento",
        "Reinforcement / backers": "Reforços",
        "Box toe": "Biqueira",
        "Counter": "Contraforte",
        "Thread": "Linha",
        "Tapes": "Fitas",
        "Hardware (eyelets / buckles / zips)": "Ilhoses / fecho",
        "Laces": "Atacadores",
        "Adornments / trims": "Enfeites",
        "Outsole": "Sola",
        "Midsole / wedge": "Entressola",
        "Insole board": "Palmilha de montagem",
        "Shank": "Alma",
        "Heel": "Salto",
        "Top-piece": "Capa",
        "Filler": "Enchimento",
        "Adhesives / primers": "Colas / primários",
        "Inner box": "Caixa",
        "Tissue / stuffing": "Papel de seda",
        "Labels / hangtags / tickets": "Etiquetas",
        "Poly bags": "Sacos",
        "Master carton (amortized / pair)": "Caixa de cartão (por par)",
        "Cutting": "Corte",
        "Stitching / closing": "Costura",
        "Lasting / assembly": "Montagem",
        "Finishing / packing": "Acabamento / embalagem",
        lines.OVERHEAD: "Custos gerais",
        lines.PROFIT: "Margem",
        lines.MOLD: "Moldes",
        lines.TESTING: "Testes",
        lines.COMMISSIONS: "Comissões",
    },
}
OWN_NAMES |= {
    "CN": {
        "Upper material 1": "Upper A",
        "Upper material 2": "Upper B",
        "Lining": "Lining mat.",
        "Sock lining / footbed": "Sock liner",
        "Reinforcement / backers": "Reinforcement",
        "Box toe": "Toe cap",
        "Counter": "Heel counter",
        "Midsole / wedge": "MD/EVA midsole",
        "Adhesives / primers": "Glue+primer",
        "Master carton (amortized / pair)": "Outer carton/pr",
        "Labels / hangtags / tickets": "Label/hangtag",
        "Stitching / closing": "Sewing",
        "Lasting / assembly": "Lasting+cementing",
        "Finishing / packing": "Finishing+packing",
    },
    "KH": {
        "Upper material 1": "Upper material",
        "Sock lining / footbed": "Insole sock",
        "Box toe": "Toe puff",
        "Adhesives / primers": "Cement",
        "Master carton (amortized / pair)": "Carton (per pair)",
        "Stitching / closing": "Sewing",
    },
    "MX": {
        "Upper material 1": "Piel corte",
        "Upper material 2": "Piel secundaria",
        "Lining": "Forro",
        "Sock lining / footbed": "Plantilla",
        "Reinforcement / backers": "Refuerzos",
        "Box toe": "Casco",
        "Counter": "Contrafuerte",
        "Thread": "Hilo",
        "Tapes": "Cintas",
        "Hardware (eyelets / buckles / zips)": "Ojillos / cierre",
        "Laces": "Agujetas",
        "Adornments / trims": "Adornos",
        "Outsole": "Suela",
        "Midsole / wedge": "Entresuela",
        "Insole board": "Plantilla de armado",
        "Shank": "Cambrillón",
        "Heel": "Tacón",
        "Top-piece": "Tapa",
        "Filler": "Relleno",
        "Adhesives / primers": "Pegamento / primer",
        "Inner box": "Caja individual",
        "Tissue / stuffing": "Papel china",
        "Labels / hangtags / tickets": "Etiquetas",
        "Poly bags": "Bolsas",
        "Master carton (amortized / pair)": "Caja master (por par)",
        "Cutting": "Corte",
        "Stitching / closing": "Pespunte",
        "Lasting / assembly": "Montado",
        "Finishing / packing": "Adorno y empaque",
    },
}
BASIS_TEXT = {
    "std_overhead": {"en": "on materials + labour", "pt": "sobre materiais + mão de obra"},
    "std_profit": {"en": "on total cost incl. overhead", "pt": "sobre custo total c/ gerais"},
    "fob": {"en": "on FOB before commission", "pt": "sobre FOB antes de comissão"},
    "commission": {"en": "on FOB before commission", "pt": "sobre FOB antes de comissão"},
}


def fmt(x: str | Decimal | None, style: str, places: int = 2) -> str:
    if x is None:
        return ""
    d = Decimal(str(x)).quantize(Decimal(1).scaleb(-places)) if places is not None else Decimal(x)
    sign = "-" if d < 0 else ""
    whole, _, frac = f"{abs(d):f}".partition(".")
    if style == "in":
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join([g for g in [head, *groups] if g] + [tail]) if head or groups else tail
        sep = "."
    else:
        whole = f"{int(whole):,}"
        if style == "eu":
            whole, sep = whole.replace(",", "."), ","
        else:
            sep = "."
    return f"{sign}{whole}{sep + frac if frac else ''}"


def plain(x: str | None) -> str:
    """A quoted input as printed: no trailing zeros beyond what the factory typed."""
    if x is None:
        return ""
    return f"{Decimal(x).normalize():f}"


# --- one reply as a list of rows ---------------------------------------------------------------


def _rows(key: dict, fid: str, noisy: bool) -> dict:
    q, exp = key["quote"], key["expected"]
    b, c = q["breakdown"], q["conditions"]
    style = NUMBER_STYLE[fid]
    pt = fid == "PT"
    own = OWN_NAMES[fid]
    printed = exp["printed"]

    def label(name: str) -> str:
        return own.get(name, name)

    def num(x, places=2):
        return fmt(x, style, places)

    def inp(x):
        s = plain(x)
        return s.replace(".", ",") if style == "eu" else s

    mats = []
    for blk in ("upper", "bottom", "packaging"):
        for row in b[blk]:
            if row["consumption"]["state"] == "not_applicable":
                continue
            missing = row["unit_price"]["state"] == "not_quoted"
            mats.append(
                {
                    "block": blk,
                    "name": label(row["name"]),
                    "unit": row.get("unit") or "",
                    "cons": inp(row["consumption"]["value"]),
                    "waste": f"{plain(str(Decimal(row['waste']['value']) * 100))}%",
                    "price": "TBC" if missing else num(row["unit_price"]["value"]),
                    "amount": "" if missing else num(printed[row["name"]]),
                }
            )
    labor = [
        {
            "name": label(r["name"]),
            "minutes": inp(r["minutes"]["value"]),
            "rate": num(r["rate_per_minute"]["value"], 4),
            "amount": num(printed[r["name"]]),
        }
        for r in b["labor"]
    ]

    def pct_text(line: dict, kind: str) -> str:
        base = line.get("stated_base") or []
        key_ = "fob" if "profit" in base and kind == "std_profit" else kind
        rate = Decimal(line["rate"]["value"]) * 100
        lang = "pt" if pt else "en"
        r = plain(str(rate))
        return f"{r.replace('.', ',') if style == 'eu' else r}% {BASIS_TEXT[key_][lang]}"

    others = [
        (
            label(lines.OVERHEAD),
            pct_text(b["overhead"], "std_overhead"),
            num(b["overhead"]["quoted_amount"]),
        ),
        (
            label(lines.PROFIT),
            pct_text(b["profit"], "std_profit"),
            num(b["profit"]["quoted_amount"]),
        ),
    ]
    m = b["mold"]
    mold_cost = Decimal(m["mold_cost"]["value"])
    if mold_cost:
        mold_basis = f"{num(mold_cost, 0)} / {fmt(m['amortization_volume']['value'], style, 0)}" + (
            " pares" if pt else " prs"
        )
    else:
        mold_basis = "sem moldes" if pt else "no tooling (existing molds)"
    others.append((label(lines.MOLD), mold_basis, num(printed[lines.MOLD])))
    others.append(
        (
            label(lines.TESTING),
            "por plano de testes" if pt else "per test plan",
            num(printed[lines.TESTING]),
        )
    )
    cm = b["commissions"]
    if cm["rate"]["state"] == "quoted" and Decimal(cm["rate"]["value"]):
        others.append(
            (
                label(lines.COMMISSIONS),
                f"{cm['party']}, {pct_text(cm, 'commission')}",
                num(cm["quoted_amount"]),
            )
        )
    else:
        others.append((label(lines.COMMISSIONS), "nenhuma" if pt else "none", num("0")))

    cur = c["currency"]
    cond = []
    cond.append(
        (
            "Moeda" if pt else "Currency",
            cur["currency"] + (f" ({cur['exchange_basis']})" if cur["exchange_basis"] else ""),
        )
    )
    cond.append(("Quantidade" if pt else "Quantity", f"{fmt(c['quantity_pairs'], style, 0)} prs"))
    sizes = ", ".join(
        f"{plain(s)}:{n}"
        for s, n in sorted(c["size_run"]["pairs"].items(), key=lambda kv: Decimal(kv[0]))
    )
    cond.append(("Grelha de tamanhos" if pt else "Size run", f"{c['size_run']['scale']} {sizes}"))
    cond.append(("Validade" if pt else "Valid until", c["validity_date"]))
    if c["payment_terms"]:
        cond.append(("Pagamento" if pt else "Payment", c["payment_terms"]))
    cond.append(("Incoterm", f"{c['incoterm']['term']} {c['incoterm']['port']}"))
    cond.append(
        (
            "Amortização de moldes" if pt else "Tooling amortized over",
            f"{fmt(c['tooling_amortization_volume'], style, 0)} prs",
        )
    )
    if c["mold_ownership"]:
        cond.append(("Propriedade dos moldes" if pt else "Mold ownership", c["mold_ownership"]))
    cond.append(("MOQ", f"{fmt(q['quoted_moq_pairs'], style, 0)} prs"))
    cond.append(("Prazo" if pt else "Lead time", f"{q['quoted_lead_time_days']} days"))

    per = (
        ("por dúzia" if pt else "per dozen")
        if b["pairs_per_price_unit"] == 12
        else ("por par" if pt else "per pair")
    )
    return {
        "factory": NAMES[fid][0],
        "email": NAMES[fid][1],
        "quote_ref": f"Q-{q['quote_id']}",
        "style": q["style_id"],
        "currency": cur["currency"],
        "per": per,
        "mats": mats,
        "labor": labor,
        "others": others,
        "cond": cond,
        "total": num(q["stated_fob"]),
        "total_label": f"TOTAL {c['incoterm']['term']}",
        "subtotals": {
            k: num(printed_sub(exp, k)) for k in ("upper", "bottom", "packaging", "labor")
        },
        "remarks": key.get("remarks"),
        "pt": pt,
        "noisy": noisy,
    }


def printed_sub(exp: dict, block: str) -> str:
    return str(
        Decimal(exp["subtotals"][block]["quoted"]).quantize(
            Decimal("0.01"), rounding="ROUND_HALF_UP"
        )
    )


def _text_lines(r: dict) -> list[str]:
    pt, noisy = r["pt"], r["noisy"]
    out = [
        f"{r['factory']}",
        f"{'Cotação' if pt else 'Quotation'} {r['quote_ref']} — {'Modelo' if pt else 'Style'} "
        f"{r['style']}",
        f"{'Preços em' if pt else 'Prices in'} {r['currency']}, {r['per']}",
        "",
    ]
    blocks = {
        "upper": "CORTE / GÁSPEA" if pt else "UPPER",
        "bottom": "FUNDO" if pt else "BOTTOM",
        "packaging": "EMBALAGEM" if pt else "PACKING",
    }
    for blk, title in blocks.items():
        out.append(title)
        for m in (x for x in r["mats"] if x["block"] == blk):
            if noisy:
                out.append(
                    f"  {m['name']}: {m['cons']} {m['unit']} +{m['waste']} @ {m['price']}"
                    f" = {m['amount'] or '(price TBC)'}"
                )
            else:
                out.append(
                    f"  {m['name']:<32} {m['cons']:>8} {m['unit']:<6} {m['waste']:>5} "
                    f"{m['price']:>12} {m['amount']:>12}"
                )
        out.append(f"  {'Subtotal':<32} {r['subtotals'][blk]:>47}")
    out.append("MÃO DE OBRA" if pt else "LABOUR")
    for lab in r["labor"]:
        out.append(
            f"  {lab['name']:<32} {lab['minutes']:>8} min @ {lab['rate']:>8} {lab['amount']:>12}"
        )
    out.append(f"  {'Subtotal':<32} {r['subtotals']['labor']:>47}")
    out.append("OUTROS" if pt else "OTHER")
    for name, basis, amount in r["others"]:
        out.append(f"  {name:<32} {basis:<46} {amount:>12}")
    out.append(f"{r['total_label']:<34} {r['total']:>59}")
    out.append("")
    out.append("CONDIÇÕES" if pt else "TERMS")
    out += [f"  {k}: {v}" for k, v in r["cond"]]
    if r["remarks"]:
        out += ["", ("Observações: " if pt else "Remarks: ") + r["remarks"]]
    return out


# --- formats -----------------------------------------------------------------------------------


def _normalize_zip(data: bytes) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            zi = zipfile.ZipInfo(info.filename, date_time=FIXED.timetuple()[:6])
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o600 << 16
            data = src.read(info.filename)
            if info.filename == "docProps/core.xml":  # openpyxl stamps save time here
                data = re.sub(
                    rb"(<dcterms:(created|modified)[^>]*>)[^<]*",
                    rb"\g<1>" + FIXED.strftime("%Y-%m-%dT%H:%M:%SZ").encode(),
                    data,
                )
            dst.writestr(zi, data)
    return buf.getvalue()


def _save(wb) -> bytes:
    wb.properties.created = wb.properties.modified = FIXED
    wb.properties.creator = wb.properties.lastModifiedBy = "sample generator"
    buf = io.BytesIO()
    wb.save(buf)
    return _normalize_zip(buf.getvalue())


def xlsx(r: dict, fid: str) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = {"VN": "Costing", "CN": "Quotation"}.get(fid, "COST SHEET")
    bold = Font(bold=True)
    ws.append([r["factory"]])
    ws.merge_cells("A1:G1")
    ws["A1"].font = Font(bold=True, size=13)
    ws.append(
        [
            f"Quote {r['quote_ref']}",
            None,
            f"Style {r['style']}",
            None,
            f"{r['currency']} {r['per']}",
        ]
    )
    ws.merge_cells("A2:B2")
    ws.merge_cells("C2:D2")
    ws.merge_cells("E2:G2")
    ws.append([])
    if fid in ("VN", "CN"):
        header = ["Item", "Usage", "Unit", "Waste", "Price", "Amount"]
        order = ("name", "cons", "unit", "waste", "price", "amount")
    else:  # INB: price before usage, waste last
        header = ["Particulars", "Rate", "Qty", "UOM", "Value", "Wastage"]
        order = ("name", "price", "cons", "unit", "amount", "waste")
    titles = {"upper": "UPPER MATERIALS", "bottom": "SOLE & BOTTOM", "packaging": "PACKING"}
    for blk, title in titles.items():
        ws.append([title])
        ws.cell(ws.max_row, 1).font = bold
        ws.append(header)
        for m in (x for x in r["mats"] if x["block"] == blk):
            ws.append([m[k] for k in order])
        ws.append(["Sub total", None, None, None, r["subtotals"][blk]])
    ws.append(["LABOUR"])
    ws.cell(ws.max_row, 1).font = bold
    ws.append(["Operation", "Minutes", "Rate/min", None, "Amount"])
    for lab in r["labor"]:
        ws.append([lab["name"], lab["minutes"], lab["rate"], None, lab["amount"]])
    ws.append(["Sub total", None, None, None, r["subtotals"]["labor"]])
    ws.append(["OTHERS"])
    ws.cell(ws.max_row, 1).font = bold
    for name, basis, amount in r["others"]:
        ws.append([name, basis, None, None, amount])
        ws.merge_cells(start_row=ws.max_row, start_column=2, end_row=ws.max_row, end_column=4)
    ws.append([r["total_label"], None, None, None, r["total"]])
    ws.cell(ws.max_row, 1).font = bold
    ws.append([])
    ws.append(["TERMS & CONDITIONS"])
    for k, v in r["cond"]:
        ws.append([k, v])
        ws.merge_cells(start_row=ws.max_row, start_column=2, end_row=ws.max_row, end_column=7)
        ws.cell(ws.max_row, 2).alignment = Alignment(wrap_text=True)
    if r["remarks"]:
        ws.append(["Remarks", r["remarks"]])
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 26
    return _save(wb)


def pdf(text_lines: list[str]) -> bytes:
    """Minimal text-only PDF (Courier, WinAnsi). Enough for a real text layer, no dependency."""
    per_page = 64
    pages = [text_lines[i : i + per_page] for i in range(0, len(text_lines), per_page)] or [[]]

    def esc(s: str) -> bytes:
        b = s.encode("cp1252", "replace")
        return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")

    objs: list[bytes] = []
    kids = []
    font_id = 3 + 2 * len(pages)
    for i, page in enumerate(pages):
        content = (
            b"BT /F1 8 Tf 36 806 Td 11 TL "
            + b" ".join(b"(" + esc(line) + b") '" for line in page)
            + b" ET"
        )
        page_id, content_id = 3 + 2 * i, 4 + 2 * i
        kids.append(f"{page_id} 0 R")
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {content_id} 0 R "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode()
        )
        objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    head = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode(),
    ]
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>"
    allobjs = head + objs + [font]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(allobjs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(allobjs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += (
        f"trailer\n<< /Size {len(allobjs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def email(r: dict, noisy: bool) -> str:
    pt = r["pt"]
    hello = "Caros senhores," if pt else "Dear Sir/Madam,"
    intro = (
        f"Junto enviamos a nossa cotação {r['quote_ref']} para o modelo {r['style']}."
        if pt
        else f"Please find below our offer {r['quote_ref']} for style {r['style']}."
    )
    body = [
        f"From: {r['factory']} <{r['email']}>",
        f"Subject: Quotation {r['quote_ref']}",
        "",
        hello,
        "",
        intro,
        "",
    ]
    lines_ = _text_lines(r)
    if noisy:
        # Conditions scattered through the prose instead of a block.
        cut = lines_.index("CONDIÇÕES" if pt else "TERMS")
        table, terms = lines_[:cut], [t.strip() for t in lines_[cut + 1 :] if t.strip()]
        body += table[2:]
        body += [
            "",
            "Regarding terms, "
            + "; ".join(t for t in terms if not t.startswith(("Remarks", "Observações")))
            + ".",
        ]
        body += [t for t in terms if t.startswith(("Remarks", "Observações"))]
        body += ["", "Pls revert at the earliest. Samples can be sent on confirmation."]
    else:
        body += lines_
    body += ["", "Best regards," if not pt else "Com os melhores cumprimentos,", r["factory"]]
    return "\n".join(body) + "\n"


def reply(key: dict, fid: str, variant: str, remarks: str | None) -> tuple[str, bytes | str]:
    kind = FORMATS[fid][variant]
    r = _rows(key, fid, noisy=variant == "noisy")
    name = f"{key['quote']['quote_id']}.{kind}"
    if kind == "xlsx":
        return name, xlsx(r, fid)
    if kind == "pdf":
        return name, pdf(_text_lines(r))
    return name, email(r, noisy=variant == "noisy")


def order_sheet(order, tech_packs) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Order"
    ws.append(
        [
            "Style",
            "Name",
            "Quantity (pairs)",
            "Delivery (in US warehouse)",
            "Size scale",
            "Size run (size:pairs)",
        ]
    )
    names = {t.style_id: t.name for t in tech_packs}
    for o in order:
        run = ", ".join(f"{plain(str(s))}:{n}" for s, n in sorted(o.size_run.pairs.items()))
        ws.append(
            [
                o.style_id,
                names[o.style_id],
                o.quantity_pairs,
                o.delivery_date.isoformat(),
                o.size_run.scale,
                run,
            ]
        )
    return _save(wb)
