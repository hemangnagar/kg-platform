"""kg: one command line for every pack."""

from __future__ import annotations

import json

import typer

from .pack import PackError, load_pack

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Knowledge graph platform: one engine, a pack per use case.")


@app.callback()
def main(data_dir: str = typer.Option(None, "--data-dir", envvar="KG_DATA_DIR",
                                      help="where pack data lives (default: inside the pack)"),
         state_dir: str = typer.Option(None, "--state-dir", envvar="KG_STATE_DIR",
                                       help="where the SQLite store and reports go (default: ./state)")):
    import os
    from pathlib import Path

    env = Path(".env")
    if env.is_file():  # KEY=VALUE lines; never overrides what the shell already set
        for line in env.read_text().splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and k and not k.startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    if data_dir:
        os.environ["KG_DATA_DIR"] = data_dir
    if state_dir:
        os.environ["KG_STATE_DIR"] = state_dir


def _pack(name: str):
    try:
        return load_pack(name)
    except PackError as e:
        typer.echo(f"pack {name} has problems:", err=True)
        for p in e.problems:
            typer.echo(f"  - {p}", err=True)
        raise typer.Exit(2)


@app.command()
def validate(pack: str = typer.Option(..., "--pack", "-p")):
    """Check a pack's files against each other without reading any data."""
    pk = _pack(pack)
    typer.echo(f"pack {pk.name} is valid: {len(pk.schema_.entities)} entity types, "
               f"{len(pk.schema_.relationships)} relationships, {len(pk.patterns)} patterns, "
               f"text lane {'on' if pk.extract.enabled else 'off'}")


@app.command()
def run(pack: str = typer.Option(..., "--pack", "-p"),
        provider: str = typer.Option("offline", help="offline | ollama | anthropic | anthropic_sync"),
        sample: bool = typer.Option(False, help="use the pack's sample instead of all data"),
        confirm_spend: bool = typer.Option(False, help="required for any paid provider")):
    """Run every stage: ingest, extract, resolve, index, patterns, checks, report."""
    from .pipeline import run_all

    pk = _pack(pack)
    if provider.startswith("anthropic") and pk.extract.enabled and not confirm_spend:
        typer.echo("anthropic costs money: add --confirm-spend (or use `kg pilot` for the estimate first)", err=True)
        raise typer.Exit(2)
    res = run_all(pk, provider=provider, sample=sample, log=typer.echo)
    _summary(res)


@app.command()
def pilot(pack: str = typer.Option(..., "--pack", "-p"),
          confirm_spend: bool = typer.Option(False, help="actually call the API (costs money)"),
          full: bool = typer.Option(False, help="read every document instead of the pack's sample"),
          spend_cap: float = typer.Option(None, help="spend cap in USD for this run only (default: the pack's)")):
    """Sample the corpus, print the cost estimate; with --confirm-spend, run the paid text lane."""
    from .pipeline import pilot as run_pilot

    pk = _pack(pack)
    if spend_cap is not None:
        pk.meta.cost.spend_cap_usd = spend_cap
    res = run_pilot(pk, confirm_spend=confirm_spend, log=typer.echo, full=full)
    _summary(res)


@app.command()
def fetch(pack: str = typer.Option(..., "--pack", "-p")):
    """Download the pack's public dataset."""
    from .fetch import fetch as do_fetch

    do_fetch(_pack(pack), log=typer.echo)


@app.command()
def serve(pack: str = typer.Option(..., "--pack", "-p"), host: str = "127.0.0.1", port: int = 8000):
    """Open the search screen for a pack that has been run."""
    import uvicorn

    from .app import create_app

    pk = _pack(pack)
    typer.echo(f"open http://{host}:{port}")
    uvicorn.run(create_app(pk), host=host, port=port, log_level="warning")


@app.command()
def report(pack: str = typer.Option(..., "--pack", "-p")):
    """Print the latest report for a pack."""
    from pathlib import Path
    import os

    p = Path(os.environ.get("KG_STATE_DIR", "state")) / "reports" / f"{pack}-latest.md"
    if not p.exists():
        typer.echo("no report yet: run `kg run` or `kg pilot` first", err=True)
        raise typer.Exit(1)
    typer.echo(p.read_text())


@app.command()
def explain(entity: str, pack: str = typer.Option(..., "--pack", "-p")):
    """Show why an entity was merged with others, and where its facts came from."""
    from .resolve import explain as ex
    from .store import Store

    st = Store.for_pack(pack)
    e = st.entity(entity)
    if not e:
        typer.echo("no such entity", err=True)
        raise typer.Exit(1)
    typer.echo(json.dumps(e, indent=2))
    for m in ex(st, entity):
        typer.echo(f"merge: {m['from_id']} + {m['to_id']} by {m['rule']} ({m['score']})")
    for r in st.db.execute("SELECT * FROM entity_sources WHERE entity_id=? LIMIT 20", (entity,)):
        typer.echo(f"source: {r['lane']} {r['doc_id'] or ''} {r['field'] or ''} {(r['quote'] or '')[:80]}")


def _summary(res: dict):
    g = res.get("golden") or []
    if g:
        typer.echo(f"checks: {sum(x['passed'] for x in g)} of {len(g)} passed")
        for x in g:
            if not x["passed"]:
                typer.echo(f"  FAIL {x['name']}: {x['detail']}")


if __name__ == "__main__":
    app()
