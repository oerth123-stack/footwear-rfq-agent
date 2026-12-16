"""Command line. Nothing here sends anything anywhere: every output is a file."""

from pathlib import Path

import typer

app = typer.Typer(no_args_is_help=True, add_completion=False)
SAMPLE_DIR = Path("data/sample")


@app.callback()
def _root() -> None:
    """RFP agent prototype (sample data only)."""


@app.command("generate-sample")
def generate_sample(out: Path = SAMPLE_DIR, seed: int | None = None) -> None:
    """Write the sample RFP, 42 answer keys and 84 messy replies."""
    from rfp_agent.sample import catalog, generate

    files = generate.generate(out, seed if seed is not None else catalog.SEED)
    typer.echo(f"wrote {len(files)} files under {out}")


@app.command()
def intake(src: Path = SAMPLE_DIR, out: Path = Path("out")) -> None:
    """Tech packs + order sheet + factory list -> one RFQ package per factory (files only)."""
    from rfp_agent.intake import build_packages, load_event

    event = load_event(src)
    files = build_packages(event, out / event.rfp_id)
    typer.echo(f"wrote {len(files)} files under {out / event.rfp_id}; nothing was sent")


@app.command()
def compare(
    src: Path = SAMPLE_DIR,
    config: Path = Path("config/landed.toml"),
    out: Path = Path("out"),
) -> None:
    """Landed cost and the per-style comparison table (files only, no model)."""
    from rfp_agent.compare import compare_all, load_quotes, render_markdown, to_json
    from rfp_agent.intake import load_event
    from rfp_agent.landed import load_config, load_hts

    event = load_event(src)
    cfg = load_config(config)
    table = compare_all(event, load_quotes(src), cfg, load_hts(Path(cfg.hts_export)))
    folder = out / event.rfp_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "comparison.md").write_text(render_markdown(event, table, cfg))
    (folder / "comparison.json").write_text(to_json(table) + "\n")
    typer.echo(f"wrote {folder / 'comparison.md'} and comparison.json")


@app.command()
def read(
    variant: str = typer.Option("clean", help="clean or noisy"),
    only: str = typer.Option("", help="Comma-separated quote ids, e.g. INB_S03,KH_S05"),
    model: str = typer.Option("", help="Claude model id; default from config/models.toml"),
    batch: bool = typer.Option(False, help="Use the Message Batches API (half price, slower)"),
    src: Path = SAMPLE_DIR,
    models_config: Path = Path("config/models.toml"),
    out: Path = Path("out"),
) -> None:
    """Claude reads supplier replies into quotes (one JSON file per reply). Nothing is sent."""
    from decimal import Decimal

    from rfp_agent import llm
    from rfp_agent.intake import load_event
    from rfp_agent.reader import read_all

    mc = llm.load_models(models_config)
    model = model or mc.reader
    event = load_event(src)
    docs = sorted(p for p in (src / "replies" / variant).iterdir() if p.is_file())
    if only:
        wanted = set(only.split(","))
        docs = [p for p in docs if p.stem in wanted]
    ledger = llm.Ledger(mc.ledger, mc.cap_usd)
    per = ledger.per_call(model, "read")
    if per is None and len(docs) > 3:
        typer.echo("no cost history for this model: run a pilot of 3 documents first", err=True)
        raise typer.Exit(2)
    estimate = (per or Decimal("0.25")) * len(docs) * (Decimal("0.5") if batch else 1)
    folder = out / event.rfp_id / "reads" / model / variant
    try:
        recs = read_all(
            event, docs, model=model, effort=mc.effort, out=folder, client=llm.make_client(),
            ledger=ledger, prices=mc.prices, batch=batch, estimate=estimate,
        )  # fmt: skip
    except llm.BudgetExceeded as e:
        typer.echo(f"stopped: {e}", err=True)
        raise typer.Exit(3) from None
    failed = [r["quote_id"] for r in recs if r["quote"] is None]
    usd = sum(Decimal(r["usd"]) for r in recs)
    typer.echo(
        f"read {len(recs) - len(failed)}/{len(recs)} replies with {model} for ${usd:.4f} "
        f"(session total ${ledger.spent():.4f} of ${mc.cap_usd}); wrote {folder}"
    )
    for qid in failed:
        typer.echo(f"  could not read {qid}", err=True)


AWARD_CFG = Path("config/award.toml")
LANDED_CFG = Path("config/landed.toml")


READS_HELP = "A reads folder from `rfp-agent read` (default: quotes from the answer keys)"


def _inputs(src: Path, config: Path, reads: Path | None = None):
    """Inputs, plus the reader's flags per quote id when quotes come from Claude's reads."""
    from rfp_agent.compare import load_quotes
    from rfp_agent.intake import load_event
    from rfp_agent.landed import load_config, load_hts
    from rfp_agent.reader import load_reads
    from rfp_agent.scenarios import Inputs

    cfg = load_config(config)
    quotes, flags = load_reads(reads) if reads else (load_quotes(src), {})
    return Inputs(load_event(src), quotes, cfg, load_hts(Path(cfg.hts_export))), flags


@app.command()
def clarify(
    reads: Path = typer.Option(..., help=READS_HELP),
    src: Path = SAMPLE_DIR,
    config: Path = Path("config/landed.toml"),
    models_config: Path = Path("config/models.toml"),
    out: Path = Path("out"),
) -> None:
    """Draft one clarification question per gap, one file per factory. Never sent."""
    from rfp_agent import llm
    from rfp_agent.clarify import draft_all
    from rfp_agent.compare import compare_all

    inp, flags = _inputs(src, config, reads)
    mc = llm.load_models(models_config)
    rows = compare_all(inp.event, inp.quotes, inp.cfg, inp.hts, flags)
    try:
        paths = draft_all(
            inp.event, rows, model=mc.writer, effort=mc.effort,
            out=out / inp.event.rfp_id / "clarifications", client=llm.make_client(),
            ledger=llm.Ledger(mc.ledger, mc.cap_usd), prices=mc.prices,
        )  # fmt: skip
    except llm.BudgetExceeded as e:
        typer.echo(f"stopped: {e}", err=True)
        raise typer.Exit(3) from None
    typer.echo(f"drafted {len(paths)} files under {paths[0].parent if paths else out}; none sent")


def _recommend(inp, award_config: Path, cfg=None, reader_flags=None):
    from rfp_agent.award import load_award_config, recommend
    from rfp_agent.compare import compare_all

    table = compare_all(inp.event, inp.quotes, cfg or inp.cfg, inp.hts, reader_flags)
    return recommend(inp.event, table, load_award_config(award_config))


@app.command("recommend")
def recommend_cmd(
    src: Path = SAMPLE_DIR,
    config: Path = LANDED_CFG,
    award_config: Path = AWARD_CFG,
    out: Path = Path("out"),
    reads: Path | None = typer.Option(None, help=READS_HELP),
) -> None:
    """Score every factory per style and recommend one (files only; records nothing)."""
    from rfp_agent.award import render_markdown, to_json
    from rfp_agent.compare import compare_all
    from rfp_agent.compare import render_markdown as table_md
    from rfp_agent.compare import to_json as table_json

    inp, flags = _inputs(src, config, reads)
    recs = _recommend(inp, award_config, reader_flags=flags)
    folder = out / inp.event.rfp_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "recommendation.md").write_text(render_markdown(inp.event, recs) + "\n")
    (folder / "recommendation.json").write_text(to_json(recs) + "\n")
    table = compare_all(inp.event, inp.quotes, inp.cfg, inp.hts, flags)
    (folder / "comparison.md").write_text(table_md(inp.event, table, inp.cfg))
    (folder / "comparison.json").write_text(table_json(table) + "\n")
    for r in recs:
        typer.echo(r.reasons[0])
    typer.echo(f"wrote {folder / 'recommendation.md'} and comparison.md/.json; no award recorded")


@app.command()
def award(
    style: str = typer.Option(..., help="Style id, e.g. S04"),
    factory: str = typer.Option(..., help="Factory id, e.g. KH"),
    approver: str = typer.Option("", help="Full name of the person making the award (required)"),
    reason: str = typer.Option("", help="Required to award anything but the recommended factory"),
    src: Path = SAMPLE_DIR,
    config: Path = LANDED_CFG,
    award_config: Path = AWARD_CFG,
    out: Path = Path("out"),
    reads: Path | None = typer.Option(None, help=READS_HELP),
) -> None:
    """Record one award, decided by a named person. The tool never awards on its own."""
    from rfp_agent.award import AwardRefused, _now, record_award

    inp, flags = _inputs(src, config, reads)
    recs = _recommend(inp, award_config, reader_flags=flags)
    path = out / inp.event.rfp_id / "awards.jsonl"
    try:
        entry = record_award(
            path,
            inp.event,
            recs,
            style_id=style,
            factory_id=factory,
            approver=approver,
            reason=reason,
            now=_now(),
            landed_as_of=str(inp.cfg.as_of),
        )
    except AwardRefused as e:
        typer.echo(f"refused: {e}", err=True)
        raise typer.Exit(2) from None
    kind = (
        "override of " + str(entry["recommended_factory_id"])
        if entry["is_override"]
        else "as recommended"
    )
    typer.echo(
        f"recorded {entry['award_id']}: {style} -> {entry['factory_name']} ({kind}), "
        f"approved by {entry['approver']}, in {path}; nothing was sent"
    )


@app.command()
def demo(
    src: Path = SAMPLE_DIR,
    config: Path = LANDED_CFG,
    award_config: Path = AWARD_CFG,
    out: Path = Path("out"),
) -> None:
    """End to end on the sample: bid packages, landed cost, three scenarios, recommendation.
    Writes files only; records no award."""

    from rfp_agent import award as aw
    from rfp_agent import scenarios as sc
    from rfp_agent.compare import compare_all, render_markdown, to_json
    from rfp_agent.intake import build_packages

    inp, _ = _inputs(src, config)
    folder = out / inp.event.rfp_id
    files = build_packages(inp.event, folder)
    typer.echo(
        f"1. intake: {len(files)} bid-package files for {len(inp.event.factories)} factories"
    )
    table = compare_all(inp.event, inp.quotes, inp.cfg, inp.hts)
    (folder / "comparison.md").write_text(render_markdown(inp.event, table, inp.cfg))
    (folder / "comparison.json").write_text(to_json(table) + "\n")
    typer.echo(f"2. landed cost: {sum(map(len, table.values()))} quotes across {len(table)} styles")
    runs = _demo_scenarios(inp)
    (folder / "scenarios.md").write_text(sc.render_markdown(runs) + "\n")
    (folder / "scenarios.json").write_text(
        aw.json.dumps(
            aw._plain(
                [
                    {
                        "name": r.name,
                        "inputs": r.inputs,
                        "assumptions": r.assumptions,
                        "moved": r.moved,
                    }
                    for r in runs
                ]
            ),
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    typer.echo("3. scenarios: India +15 points; S05 split MX/INA 50/50; S05 40 days earlier")
    recs = _recommend(inp, award_config)
    after = _recommend(inp, award_config, runs[0].cfg_after)
    md = aw.render_markdown(inp.event, recs)
    md += "\n" + aw.render_markdown(inp.event, after, "If India's tariff rises 15 points")
    (folder / "recommendation.md").write_text(md + "\n")
    (folder / "recommendation.json").write_text(aw.to_json(recs) + "\n")
    typer.echo("4. recommendation (a person decides):")
    for r, a in zip(recs, after, strict=True):
        change = "" if r.winner == a.winner else f"  [India +15 points: {a.winner}]"
        typer.echo(f"   {r.reasons[0]}{change}")
    typer.echo(f"wrote {folder}; no award recorded, nothing was sent. To record one:")
    typer.echo('   rfp-agent award --style S01 --factory <ID> --approver "First Last"')


def _demo_scenarios(inp):
    """The three scenarios the demo and the sheet show."""
    from decimal import Decimal

    from rfp_agent import scenarios as sc

    return [
        sc.tariff_change(inp, "IN", Decimal("0.15")),
        sc.split_award(inp, "S05", "MX", "INA", Decimal("0.5")),
        sc.pull_forward(inp, "S05", 40),
    ]


@app.command()
def memo(
    src: Path = SAMPLE_DIR,
    models_config: Path = Path("config/models.toml"),
    out: Path = Path("out"),
) -> None:
    """Claude drafts a one-page award memo from recommendation.json and comparison.json (run
    `recommend` first). Rejected unless every number in it is in those files."""
    from rfp_agent import llm
    from rfp_agent.intake import load_event
    from rfp_agent.memo import write_memo

    folder = out / load_event(src).rfp_id
    mc = llm.load_models(models_config)
    try:
        path, bad = write_memo(
            folder, model=mc.writer, effort=mc.effort, client=llm.make_client(),
            ledger=llm.Ledger(mc.ledger, mc.cap_usd), prices=mc.prices,
        )  # fmt: skip
    except llm.BudgetExceeded as e:
        typer.echo(f"stopped: {e}", err=True)
        raise typer.Exit(3) from None
    if path is None:
        typer.echo(f"memo rejected twice; untraced numbers: {', '.join(bad)}", err=True)
        raise typer.Exit(4)
    typer.echo(f"wrote {path}; every number traced to the JSON files; nothing was sent")


@app.command()
def sheet(
    src: Path = SAMPLE_DIR,
    config: Path = LANDED_CFG,
    award_config: Path = AWARD_CFG,
    out: Path = Path("out"),
    reads: Path | None = typer.Option(None, help=READS_HELP),
) -> None:
    """One self-contained HTML page: intake, normalization, landed cost, scenarios, award."""
    import json

    from rfp_agent.compare import compare_all
    from rfp_agent.sheet import render

    inp, flags = _inputs(src, config, reads)
    table = compare_all(inp.event, inp.quotes, inp.cfg, inp.hts, flags)
    recs = _recommend(inp, award_config, reader_flags=flags)
    reader = None
    if reads:
        recs_files = [json.loads(p.read_text()) for p in sorted(reads.glob("*.json"))]
        reader = {
            "model": recs_files[0]["model"] if recs_files else "?",
            "documents": len(recs_files),
            "read": sum(r["quote"] is not None for r in recs_files),
        }
    folder = out / inp.event.rfp_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "comparison_sheet.html"
    path.write_text(render(inp.event, table, _demo_scenarios(inp), recs, reader))
    typer.echo(f"wrote {path}")


@app.command("eval")
def eval_cmd(
    models: str = typer.Option(
        "claude-haiku-5-5,claude-sonnet-5-5,claude-opus-5-5", help="Comma-separated model ids"
    ),
    variants: str = typer.Option("clean,noisy"),
    src: Path = SAMPLE_DIR,
    config: Path = LANDED_CFG,
    award_config: Path = AWARD_CFG,
    out: Path = Path("out"),
) -> None:
    """Score saved reads (from `rfp-agent read --batch`) against the answer keys. No API calls."""
    import json

    from rfp_agent.award import load_award_config
    from rfp_agent.evals import render_markdown, score

    inp, _ = _inputs(src, config)
    ac = load_award_config(award_config)
    folder = out / inp.event.rfp_id
    results = []
    for m in models.split(","):
        for v in variants.split(","):
            reads = folder / "reads" / m / v
            r = score(inp.event, inp.cfg, inp.hts, ac, src, reads)
            results.append({"variant": v, **r})
            typer.echo(f"{m} {v}: fields {r['field_accuracy']}, faults {r['faults_caught_share']}")
    (folder / "eval").mkdir(parents=True, exist_ok=True)
    (folder / "eval" / "results.json").write_text(json.dumps(results, indent=1) + "\n")
    (folder / "eval" / "results.md").write_text(render_markdown(results) + "\n")
    typer.echo(f"wrote {folder / 'eval'}")


@app.command("app")
def app_cmd(
    port: int = typer.Option(8780, help="Port on 127.0.0.1 (local only)"),
    reads: Path | None = typer.Option(None, help=READS_HELP),
    src: Path = SAMPLE_DIR,
    config: Path = LANDED_CFG,
    award_config: Path = AWARD_CFG,
    out: Path = Path("out"),
) -> None:
    """Local multi-page web app over the engine (127.0.0.1 only). Nothing sends."""
    from rfp_agent.web import App, serve

    serve(App(src=src, out=out, reads=reads, config=config, award_config=award_config), port)


def main() -> None:
    app()
