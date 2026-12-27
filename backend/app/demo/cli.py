"""`flask seed-demo` (F-20). See app.demo.seed for what it creates."""

import secrets

import click
from flask import current_app

from app.demo.seed import DemoSeedRefused, seed_demo


def register_cli(app) -> None:
    @app.cli.command("seed-demo")
    @click.option(
        "--password",
        envvar="DEMO_PASSWORD",
        default=None,
        help="Password for every demo account (or DEMO_PASSWORD). A random one is generated when omitted.",
    )
    def seed_demo_command(password):
        """Create the fictional demo organization (spec Section 16). Development only."""
        generated = password is None
        password = password or secrets.token_urlsafe(12)
        try:
            summary = seed_demo(current_app.config["ENV_NAME"], password)
        except DemoSeedRefused as exc:
            raise click.ClickException(str(exc)) from exc

        click.echo(f"Created {summary['organization']} ({summary['organization_id']}).")
        click.echo("Demo accounts (development only):")
        for role, email in summary["accounts"]:
            click.echo(f"  {role:<17} {email}")
        if generated:
            click.echo(f"Password for every account (shown once): {password}")
        else:
            click.echo("Password: the one you supplied.")
